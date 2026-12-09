"""Static analysis with ruff and the validator's static_analysis tool (no LLM, no Docker)."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

from code_review import memory
from code_review.schemas import Finding, ReviewRequest, SourceFile
from code_review.tools import validation_tools
from code_review.tools.static_analysis import run_ruff
from code_review.tools.validation_tools import static_analysis

DISCOUNT = (Path(__file__).parent.parent / "examples" / "discount.py").read_text(encoding="utf-8")


def tool_context(finding_line: int) -> SimpleNamespace:
    """A stand-in for ADK's ToolContext: the tool only uses `.state`.

    The state holds the reviewed file and one finding F1 at `finding_line`,
    as prepare_review and queue_findings would have written them.
    """
    finding = Finding(id="F1", file="shop/discount.py", line=finding_line, category="security",
                      severity="high", title="SQL injection", explanation="...")
    request = ReviewRequest(files=[SourceFile(path="shop/discount.py", content=DISCOUNT)])
    return SimpleNamespace(state={
        memory.REQUEST: request.model_dump(),
        memory.LEDGER: memory.add_findings({}, [finding]),
    })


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
