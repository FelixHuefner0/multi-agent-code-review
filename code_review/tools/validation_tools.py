"""The validator's tools. They write verdicts straight into the findings ledger.

Owner: Person 2 (Tools & Security). This is a minimal baseline.

The verdict comes from executing a test, not from the LLM's opinion:

    test passes                          → refuted   (the claimed bug does not show up)
    test fails (assertion or exception)  → confirmed
    test itself is broken or times out   → inconclusive

`run_test` takes a Pydantic model, so its arguments are validated against a
JSON schema (structured tool input).

`static_analysis` is the exception: it only returns evidence (ruff issues at the
finding's line) for findings that cannot be tested, and records no verdict,
because static analysis has false positives.
"""

import subprocess

from google.adk.tools.tool_context import ToolContext
from pydantic import BaseModel, Field

from .. import memory
from ..schemas import LedgerEntry, ReviewRequest, Validation
from .sandbox import run_python
from .static_analysis import run_ruff

# Errors that usually mean the generated test is broken, not the reviewed code.
_BROKEN_TEST_MARKERS = ("SyntaxError", "IndentationError", "ImportError", "ModuleNotFoundError")

# Static analysis issues this many lines above or below a finding still belong to it.
LINE_TOLERANCE = 2


class BugCheck(BaseModel):
    finding_id: str = Field(description="Id of the finding this test checks, e.g. 'F1'")
    test_code: str = Field(
        description=(
            "A standalone Python script. Import the reviewed code by its path "
            "(e.g. 'from src.app import parse' for src/app.py) and use plain assert "
            "statements that encode the CORRECT behaviour. The script must fail "
            "if and only if the finding is a real bug."
        )
    )


def classify(exit_code: int, output: str, timed_out: bool) -> str:
    if timed_out or any(marker in output for marker in _BROKEN_TEST_MARKERS):
        return "inconclusive"
    return "refuted" if exit_code == 0 else "confirmed"


def _store(tool_context: ToolContext, validation: Validation) -> None:
    ledger = tool_context.state.get(memory.LEDGER, {})
    tool_context.state[memory.LEDGER] = memory.record_validation(ledger, validation)


def run_test(check: BugCheck, tool_context: ToolContext) -> dict:
    """Runs a test script against the reviewed code in a sandbox and records the verdict.

    Args:
        check: The finding id and the Python test script.

    Returns:
        The verdict ('confirmed', 'refuted' or 'inconclusive') and the test output.
    """
    request = ReviewRequest.model_validate(tool_context.state[memory.REQUEST])
    result = run_python(request.files, check.test_code)
    verdict = classify(result.exit_code, result.output, result.timed_out)
    _store(tool_context, Validation(finding_id=check.finding_id, verdict=verdict, evidence=result.output[-500:]))
    return {"finding_id": check.finding_id, "verdict": verdict, "output": result.output}


def mark_not_testable(finding_id: str, reason: str, tool_context: ToolContext) -> dict:
    """Records that a finding cannot be checked with an executable test
    (e.g. a design issue or a vulnerability that needs a network or database).

    Args:
        finding_id: Id of the finding, e.g. 'F3'.
        reason: One sentence why no test is possible.
    """
    _store(tool_context, Validation(finding_id=finding_id, verdict="not_testable", evidence=reason))
    return {"finding_id": finding_id, "verdict": "not_testable"}


def static_analysis(finding_id: str, tool_context: ToolContext) -> dict:
    """Runs a static analyser (ruff with security rules) on the reviewed code and returns
    the issues it reports at the finding's location. Use it for findings you cannot test,
    before calling mark_not_testable, and quote matching issue codes in the reason.
    The result is evidence only: it does not record a verdict.

    Args:
        finding_id: Id of the finding, e.g. 'F3'.

    Returns:
        The issues near the finding's line (code, line, message), or an error.
    """
    # The file and line come from the ledger, not from the LLM, so they cannot be made up.
    ledger = tool_context.state.get(memory.LEDGER, {})
    if finding_id not in ledger:
        return {"finding_id": finding_id, "error": f"Unknown finding id {finding_id!r}."}
    finding = LedgerEntry.model_validate(ledger[finding_id]).finding

    request = ReviewRequest.model_validate(tool_context.state[memory.REQUEST])
    try:
        issues = run_ruff(request.files)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        # An exception would abort the whole workflow; an error dict lets the LLM carry on.
        return {"finding_id": finding_id, "error": f"Static analysis failed: {error}"}

    nearby = [
        issue for issue in issues
        if issue.file == finding.file and abs(issue.line - finding.line) <= LINE_TOLERANCE
    ]
    return {"finding_id": finding_id, "issues": [issue.model_dump() for issue in nearby]}
