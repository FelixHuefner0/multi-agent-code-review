import re

import pytest

from benchmark.cases import load_case_pairs
from benchmark.pilot import PILOT_MANIFEST, check_pair
from benchmark.run_evidence_comparison import compare_evidence
from code_review.config import MAX_CONTEXT_CHARS
from code_review.memory import render_code_context
from code_review.schemas import FindingList
from code_review.tools.sandbox import SandboxResult
from tests.conftest import ScriptedLlm, text


@pytest.fixture
def eligible_pair():
    pair = load_case_pairs(PILOT_MANIFEST)[0]

    def execute(files, _script):
        output = "failed" if files == pair.faulty.request.files else "passed"
        return SandboxResult(exit_code=0, output=output)

    return pair, {pair.id: check_pair(pair, execute)}


@pytest.mark.asyncio
async def test_same_reviewer_request_except_for_observed_test_result(eligible_pair):
    pair, evidence = eligible_pair
    model = ScriptedLlm(turns=[text({"findings": []}) for _ in range(4)])

    report = await compare_evidence([pair], evidence, model, concurrency=1)

    assert len(model.requests) == 4
    for version, observation in ((pair.faulty, "failed"), (pair.corrected, "passed")):
        code_context = render_code_context(version.request, MAX_CONTEXT_CHARS)
        payloads = []
        for request in model.requests:
            if code_context not in request.config.system_instruction:
                continue
            assert request.config.response_schema is FindingList
            assert not request.tools_dict
            assert len(request.contents) == 1
            assert request.contents[0].role == "user"
            assert len(request.contents[0].parts) == 1
            message = request.contents[0].parts[0].text
            assert message.count("<test_result>") == message.count("</test_result>") == 1
            match = re.search(r"<test_result>(.*?)</test_result>", message, re.DOTALL)
            assert match is not None
            payloads.append((match.group(1).strip(), request))

        assert len(payloads) == 2
        static, with_test = sorted(payloads, key=lambda payload: bool(payload[0]))
        assert static[0] == ""
        assert observation in with_test[0]
        evidence_free_request = with_test[1].model_copy(deep=True)
        part = evidence_free_request.contents[0].parts[0]
        part.text = re.sub(r"<test_result>.*?</test_result>", "<test_result></test_result>", part.text, flags=re.DOTALL)
        static_request = static[1].model_copy(deep=True)
        part = static_request.contents[0].parts[0]
        part.text = re.sub(r"<test_result>\s*</test_result>", "<test_result></test_result>", part.text)
        assert static_request == evidence_free_request

    assert report["coverage"]["common_complete_pairs"] == 1
    assert {(run["variant"], run["arm"]) for run in report["runs"]} == {
        ("static", "faulty"),
        ("static", "corrected"),
        ("with_test_result", "faulty"),
        ("with_test_result", "corrected"),
    }


@pytest.mark.asyncio
async def test_ineligible_pair_still_gets_two_static_reviews(eligible_pair):
    pair, _ = eligible_pair
    evidence = {pair.id: check_pair(pair, lambda *_: SandboxResult(exit_code=124, output="", timed_out=True))}
    model = ScriptedLlm(turns=[text({"findings": []}) for _ in range(2)])

    report = await compare_evidence([pair], evidence, model, concurrency=1)

    assert len(model.requests) == 2
    assert [run["variant"] for run in report["runs"]] == ["static", "static"]
    assert report["coverage"]["common_complete_pairs"] == 0


@pytest.mark.asyncio
async def test_failed_review_excludes_pair_from_the_paired_comparison(eligible_pair):
    pair, evidence = eligible_pair
    model = ScriptedLlm(turns=[text({"findings": []}) for _ in range(3)] + [text("not json")])

    report = await compare_evidence([pair], evidence, model, concurrency=1)

    assert len(model.requests) == 4
    assert sorted(run["status"] for run in report["runs"]) == ["invalid_output", "success", "success", "success"]
    assert report["coverage"]["common_complete_pairs"] == 0
