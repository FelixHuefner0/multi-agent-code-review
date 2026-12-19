"""Short-term memory: ledger reducer, context budget and review assembly."""

import pytest

from code_review import memory
from code_review.agent import build_review, parse_request
from code_review.schemas import Finding, ReviewRequest, SupervisorDecision, Validation


def make_finding(finding_id: str) -> Finding:
    return Finding(id=finding_id, file="a.py", line=1, category="correctness", severity="high",
                   title="t", explanation="e")


def ledger_with(**verdicts: str) -> dict:
    ledger = memory.add_findings({}, [make_finding(i) for i in verdicts])
    for finding_id, verdict in verdicts.items():
        ledger = memory.record_validation(ledger, Validation(finding_id=finding_id, verdict=verdict, evidence=""))
    return ledger


def test_restating_a_finding_clears_its_old_verdict():
    ledger = ledger_with(F1="refuted")
    ledger = memory.add_findings(ledger, [make_finding("F1")])
    assert ledger["F1"]["validation"] is None


def test_validation_for_unknown_finding_is_ignored():
    assert memory.record_validation({}, Validation(finding_id="X", verdict="confirmed", evidence="")) == {}


def test_build_review_respects_test_verdicts():
    ledger = ledger_with(F1="confirmed", F2="refuted", F3="not_testable", F4="inconclusive")
    decision = SupervisorDecision(summary="s", recommendation="request_changes", keep_unverified=["F2", "F3"])
    kept = [f.id for f in build_review(decision, ledger).findings]
    assert kept == ["F1", "F3"]   # F2 refuted by a test: the supervisor cannot keep it


def test_refuted_high_and_kept_medium_findings_do_not_block_review():
    ledger = memory.add_findings({}, [make_finding("F1"), make_finding("F2").model_copy(update={"severity": "medium"})])
    ledger = memory.record_validation(ledger, Validation(finding_id="F1", verdict="refuted", evidence="Test passed."))
    ledger = memory.record_validation(ledger, Validation(finding_id="F2", verdict="not_testable", evidence="Static note."))
    decision = SupervisorDecision(summary="Keep the note.", recommendation="request_changes", keep_unverified=["F1", "F2"])

    result = build_review(decision, ledger)

    assert result.recommendation == "approve"
    assert [(finding.id, finding.verdict) for finding in result.findings] == [("F2", "not_testable")]


@pytest.mark.parametrize("verdict", ["confirmed", "not_testable"])
def test_kept_high_finding_blocks_review_even_if_supervisor_approves(verdict):
    ledger = ledger_with(F1=verdict)
    decision = SupervisorDecision(summary="One high finding.", recommendation="approve", keep_unverified=["F1"])

    assert build_review(decision, ledger).recommendation == "request_changes"


def test_context_budget_puts_changed_files_first_and_omits_the_rest():
    request = ReviewRequest(
        files=[{"path": "big.py", "content": "x = 1\n" * 500}, {"path": "changed.py", "content": "y = 2\n"}],
        diff="--- a/changed.py\n+++ b/changed.py\n+y = 2",
    )
    rendered = memory.render_code_context(request, max_chars=600)
    assert rendered.index("changed.py") < rendered.index("big.py")
    assert "## File: big.py\n(omitted: over the context budget)" in rendered
    assert "   1 | y = 2" in rendered


def test_plain_text_is_reviewed_as_snippet():
    assert parse_request("print('hi')").files[0].path == "snippet.py"
    request = ReviewRequest(files=[{"path": "a.py", "content": "pass"}])
    assert parse_request(request.model_dump_json()) == request
