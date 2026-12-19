"""Static analysis with ruff and the validator's static_analysis tool (no LLM, no Docker)."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

from code_review import memory
from code_review.schemas import Finding, ReviewRequest, SourceFile, Validation
from code_review.tools import validation_tools
from code_review.tools.static_analysis import StaticIssue, run_ruff
from code_review.tools.validation_tools import format_static_evidence, mark_not_testable, static_analysis

DISCOUNT = (Path(__file__).parent.parent / "examples" / "discount.py").read_text(encoding="utf-8")


def tool_context(finding_line: int) -> SimpleNamespace:
    """A stand-in for the ADK tool state and round controls.

    The state holds the reviewed file and one finding F1 at `finding_line`,
    as prepare_review and queue_findings would have written them.
    """
    finding = Finding(id="F1", file="shop/discount.py", line=finding_line, category="security",
                      severity="high", title="SQL injection", explanation="...")
    request = ReviewRequest(files=[SourceFile(path="shop/discount.py", content=DISCOUNT)])
    return SimpleNamespace(
        state={
            memory.REQUEST: request.model_dump(),
            memory.LEDGER: memory.add_findings({}, [finding]),
        },
        invocation_id="review-1",
        actions=SimpleNamespace(skip_summarization=None),
    )


# ── run_ruff ───────────────────────────────────────────────────────────────────


def test_ruff_finds_sql_injection_in_nested_file():
    issues = run_ruff([SourceFile(path="shop/discount.py", content=DISCOUNT)])

    # Look for the one issue we expect instead of comparing the whole list,
    # so the test does not break when a ruff update adds new rules.
    sql = [issue for issue in issues if issue.code == "S608"]
    assert len(sql) == 1
    assert sql[0].line == 15
    assert sql[0].file == "shop/discount.py"      # relative, with '/' even on Windows


def test_clean_code_has_no_issues():
    issues = run_ruff([SourceFile(path="calc.py", content="def add(a, b):\n    return a + b\n")])

    assert issues == []


def test_syntax_error_is_reported_not_raised():
    issues = run_ruff([SourceFile(path="broken.py", content="def f(:\n")])

    assert issues and all(issue.code == "invalid-syntax" for issue in issues)


# ── static_analysis tool ───────────────────────────────────────────────────────


def test_tool_returns_issue_at_the_finding_line():
    result = static_analysis("F1", tool_context(finding_line=15))

    assert [issue["code"] for issue in result["issues"]] == ["S608"]


def test_tool_ignores_issues_far_from_the_finding():
    result = static_analysis("F1", tool_context(finding_line=5))     # S608 is 10 lines away

    assert result["issues"] == []


def test_tool_records_no_verdict():
    context = tool_context(finding_line=15)

    static_analysis("F1", context)

    assert context.state[memory.LEDGER]["F1"]["validation"] is None   # evidence only


def test_tool_reports_unknown_finding_id():
    result = static_analysis("F9", tool_context(finding_line=15))

    assert "error" in result


def test_tool_reports_ruff_failure_instead_of_raising(monkeypatch):
    def timeout(files):
        raise subprocess.TimeoutExpired(cmd="ruff", timeout=30)
    monkeypatch.setattr(validation_tools, "run_ruff", timeout)

    result = static_analysis("F1", tool_context(finding_line=15))

    assert "error" in result


# ── format_static_evidence ─────────────────────────────────────────────────────


def test_evidence_lists_every_issue():
    issues = [
        StaticIssue(file="a.py", line=15, code="S608", message="Possible SQL injection"),
        StaticIssue(file="a.py", line=16, code="B006", message="Mutable default argument"),
    ]

    evidence = format_static_evidence({"issues": issues})

    assert evidence == "ruff: S608 at line 15 (Possible SQL injection); B006 at line 16 (Mutable default argument)"


def test_evidence_says_when_ruff_found_nothing():
    assert format_static_evidence({"issues": []}) == "ruff: no issues near this line"


def test_evidence_reports_ruff_errors():
    evidence = format_static_evidence({"error": "Static analysis failed: timed out"})

    assert evidence == "ruff: not available (Static analysis failed: timed out)"


# ── mark_not_testable ──────────────────────────────────────────────────────────


def test_not_testable_evidence_gets_ruff_issues_attached():
    context = tool_context(finding_line=15)

    result = mark_not_testable("F1", "Needs a database.", context)

    validation = context.state[memory.LEDGER]["F1"]["validation"]
    assert validation["verdict"] == "not_testable"
    assert validation["evidence"].startswith("Needs a database. | ruff: S608 at line 15")
    assert result["evidence"] == validation["evidence"]


def test_not_testable_evidence_holds_the_real_code_when_the_reason_makes_one_up():
    """The case from a real run: the model wrote S113 before it had seen the ruff result."""
    context = tool_context(finding_line=15)

    mark_not_testable("F1", "Needs database access. ruff S113 at line 15.", context)

    assert "S608" in context.state[memory.LEDGER]["F1"]["validation"]["evidence"]


def test_not_testable_cannot_replace_a_test_verdict():
    """The LLM must not overrule an executed test, e.g. turn 'refuted' into something
    the supervisor could still keep."""
    context = tool_context(finding_line=15)
    refuted = Validation(finding_id="F1", verdict="refuted", evidence="test passed")
    context.state[memory.LEDGER] = memory.record_validation(context.state[memory.LEDGER], refuted)

    result = mark_not_testable("F1", "Needs a database.", context)

    assert "error" in result
    assert context.state[memory.LEDGER]["F1"]["validation"]["verdict"] == "refuted"


def test_not_testable_can_be_recorded_twice():
    context = tool_context(finding_line=15)

    mark_not_testable("F1", "Needs a database.", context)
    result = mark_not_testable("F1", "Needs a running web server.", context)

    assert result["verdict"] == "not_testable"
    assert context.state[memory.LEDGER]["F1"]["validation"]["evidence"].startswith("Needs a running web server.")
