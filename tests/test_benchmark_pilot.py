import json

import pytest

from benchmark.cases import load_case_pairs
from benchmark.pilot import PILOT_MANIFEST, check_pair
from code_review.memory import render_code_context
from code_review.tools.sandbox import SandboxResult


def test_pilot_requests_are_separate_and_from_the_fixed_development_split():
    split = json.loads(PILOT_MANIFEST.with_name("public-pair-splits.json").read_bytes())
    development = {record["id"]: record for record in split["development"]}
    pairs = load_case_pairs(PILOT_MANIFEST)

    assert sorted(pair.source for pair in pairs) == ["CWEval", "HumanEvalFix", "SWR-Bench"]
    for pair in pairs:
        assert pair.revision == development[pair.id]["corrected"]["revision"]
        assert pair.task_id == development[pair.id]["task_id"]
        assert pair.faulty.request.description == pair.corrected.request.description
        faulty, corrected = (version.request for version in (pair.faulty, pair.corrected))
        assert len(faulty.files) == len(corrected.files) == 1
        assert faulty.files[0].path == corrected.files[0].path
        assert faulty.diff is corrected.diff is None
        for version in (pair.faulty, pair.corrected):
            context = render_code_context(version.request, 24_000)
            assert "(omitted:" not in context
            assert pair.id not in context
            assert all(finding.description not in context for finding in pair.faulty.expected_findings)
    python_sample = load_case_pairs(PILOT_MANIFEST.with_name("humanevalfix-python-dev.json"))
    assert next(pair for pair in pairs if pair.source == "HumanEvalFix") == python_sample[0]


def test_check_repeats_identical_script_on_both_versions():
    pair = load_case_pairs(PILOT_MANIFEST)[0]
    calls = []

    def execute(files, script):
        calls.append((files, script))
        output = "failed" if files == pair.faulty.request.files else "passed"
        return SandboxResult(exit_code=0, output=output)

    result = check_pair(pair, execute)

    assert [files for files, _ in calls] == [pair.faulty.request.files] * 2 + [pair.corrected.request.files] * 2
    assert len({script for _, script in calls}) == 1
    assert result["eligible"]


@pytest.mark.parametrize(
    ("faulty_attempts", "status"),
    [
        ([SandboxResult(exit_code=0, output="passed")] * 2, "passed"),
        ([SandboxResult(exit_code=1, output="ImportError")] * 2, "execution_error"),
        ([SandboxResult(exit_code=124, output="timeout", timed_out=True)] * 2, "timeout"),
        ([SandboxResult(exit_code=0, output=value) for value in ("failed", "passed")], "failed"),
    ],
)
def test_check_excludes_nondiscriminating_flaky_or_incomplete_runs(faulty_attempts, status):
    pair = load_case_pairs(PILOT_MANIFEST)[0]
    script_results = iter([*faulty_attempts, *([SandboxResult(exit_code=0, output="passed")] * 2)])

    result = check_pair(pair, lambda _files, _script: next(script_results))

    assert not result["eligible"]
    assert result["versions"]["faulty"]["attempts"][0]["status"] == status
