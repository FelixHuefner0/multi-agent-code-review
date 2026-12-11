"""The validator's tools. They write verdicts straight into the findings ledger.

Owner: Person 2 (Tools & Security). This is a minimal baseline.

The verdict comes from executing a test, not from the LLM's opinion:

    test passes                                        → refuted   (the claimed bug does not show up)
    AssertionError                                     → confirmed (the code gives a wrong result)
    other exception raised inside a reviewed file      → confirmed (the code crashes)
    other exception raised only in the test script     → inconclusive (the test itself is broken)
    syntax/import error in the test, or a timeout      → inconclusive

The tools take flat, typed arguments; ADK turns the signatures and docstrings
into JSON schemas (structured tool input). run_test used to take one nested
Pydantic model (BugCheck), but qwen3 then often dropped one closing brace of the
tool call. Ollama could not parse the call and discarded the whole answer
(MODEL_RETURNED_NO_CONTENT with empty parts), so run_test is flat now.

`static_analysis` is the exception: it only returns evidence (ruff issues at the
finding's line) for findings that cannot be tested, and records no verdict,
because static analysis has false positives.
"""

import re
import subprocess

from google.adk.tools.tool_context import ToolContext

from .. import memory
from ..schemas import LedgerEntry, ReviewRequest, Validation
from .sandbox import run_python
from .static_analysis import run_ruff

# Errors that usually mean the generated test is broken, not the reviewed code.
_BROKEN_TEST_MARKERS = ("SyntaxError", "IndentationError", "ImportError", "ModuleNotFoundError")

# A traceback frame, e.g.  File "/work/shop/db.py", line 4, in find
_FRAME = re.compile(r'File "([^"]+)", line \d+')

# Static analysis issues this many lines above or below a finding still belong to it.
LINE_TOLERANCE = 2


def _crashed_in(output: str, paths: list[str]) -> bool:
    """True if a traceback frame in `output` belongs to one of the reviewed files.

    Distinguishes a crash in the reviewed code (a real bug) from a test that breaks
    in its own setup. Frames look like '/work/shop/db.py' in Docker and like
    'C:\\...\\tmp1234\\shop\\db.py' in the local sandbox, so paths are compared by
    their end. The leading '/' keeps 'test_db.py' from matching the reviewed 'db.py'.
    """
    frames = [frame.replace("\\", "/") for frame in _FRAME.findall(output)]
    return any(frame.endswith("/" + path) for frame in frames for path in paths)


def classify(exit_code: int, output: str, timed_out: bool, reviewed_paths: list[str]) -> str:
    """Turns the result of a test run into a verdict (see the table in the module docstring)."""
    if timed_out or any(marker in output for marker in _BROKEN_TEST_MARKERS):
        return "inconclusive"
    if exit_code == 0:
        return "refuted"
    lines = output.strip().splitlines()
    if lines and lines[-1].startswith("AssertionError"):
        return "confirmed"      # the code ran but gave a wrong result
    if _crashed_in(output, reviewed_paths):
        return "confirmed"      # the reviewed code itself raised
    return "inconclusive"       # the test broke before it reached the reviewed code


def _store(tool_context: ToolContext, validation: Validation) -> None:
    ledger = tool_context.state.get(memory.LEDGER, {})
    tool_context.state[memory.LEDGER] = memory.record_validation(ledger, validation)


def _nearby_issues(finding_id: str, tool_context: ToolContext) -> dict:
    """Returns {"issues": [StaticIssue, ...]} near the finding's line, or {"error": "..."}."""
    # The file and line come from the ledger, not from the LLM, so they cannot be made up.
    ledger = tool_context.state.get(memory.LEDGER, {})
    if finding_id not in ledger:
        return {"error": f"Unknown finding id {finding_id!r}."}
    finding = LedgerEntry.model_validate(ledger[finding_id]).finding

    request = ReviewRequest.model_validate(tool_context.state[memory.REQUEST])
    try:
        issues = run_ruff(request.files)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        # An exception would abort the whole workflow; an error dict lets the LLM carry on.
        return {"error": f"Static analysis failed: {error}"}

    nearby = [
        issue for issue in issues
        if issue.file == finding.file and abs(issue.line - finding.line) <= LINE_TOLERANCE
    ]
    return {"issues": nearby}


def format_static_evidence(result: dict) -> str:
    """Turns the result of _nearby_issues into one line of evidence for the ledger."""
    if "error" in result:
        return f"ruff: not available ({result['error']})"
    if not result["issues"]:
        return "ruff: no issues near this line"
    return "ruff: " + "; ".join(
        f"{issue.code} at line {issue.line} ({issue.message})" for issue in result["issues"]
    )


def run_test(finding_id: str, test_code: str, tool_context: ToolContext) -> dict:
    """Runs a test script against the reviewed code in a sandbox and records the verdict.

    Args:
        finding_id: Id of the finding this test checks, e.g. 'F1'.
        test_code: A standalone Python script. Import the reviewed code by its path
            (e.g. 'from src.app import parse' for src/app.py) and use plain assert
            statements that encode the CORRECT behaviour. The script must fail
            if and only if the finding is a real bug.

    Returns:
        The verdict ('confirmed', 'refuted' or 'inconclusive') and the test output.
    """
    request = ReviewRequest.model_validate(tool_context.state[memory.REQUEST])
    result = run_python(request.files, test_code)
    verdict = classify(result.exit_code, result.output, result.timed_out, [file.path for file in request.files])
    _store(tool_context, Validation(finding_id=finding_id, verdict=verdict, evidence=result.output[-500:]))
    return {"finding_id": finding_id, "verdict": verdict, "output": result.output}


def mark_not_testable(finding_id: str, reason: str, tool_context: ToolContext) -> dict:
    """Records that a finding cannot be checked with an executable test
    (e.g. a design issue or a vulnerability that needs a network or an external database).
    The static analysis issues at the finding's line are attached to the evidence
    automatically, so do not quote issue codes in the reason.
    A finding that already has a verdict from run_test cannot be marked not_testable.

    Args:
        finding_id: Id of the finding, e.g. 'F3'.
        reason: One sentence why no test is possible.

    Returns:
        The verdict 'not_testable' and the evidence that was recorded, or an error.
    """
    # A test verdict must not be replaced by the LLM's opinion: a refuted finding turned
    # into not_testable could be kept by the supervisor, and an inconclusive one would
    # skip the rebuttal round.
    entry = tool_context.state.get(memory.LEDGER, {}).get(finding_id)
    validation = entry and entry["validation"]
    if validation and validation["verdict"] != "not_testable":
        return {"finding_id": finding_id,
                "error": f"{finding_id} already has a test verdict: {validation['verdict']}. It is kept."}

    # ruff runs here instead of trusting the LLM to copy its results: a model that calls
    # static_analysis and mark_not_testable in the same turn has not seen the result yet.
    static = format_static_evidence(_nearby_issues(finding_id, tool_context))
    evidence = f"{reason} | {static}"
    _store(tool_context, Validation(finding_id=finding_id, verdict="not_testable", evidence=evidence))
    return {"finding_id": finding_id, "verdict": "not_testable", "evidence": evidence}


def static_analysis(finding_id: str, tool_context: ToolContext) -> dict:
    """Runs a static analyser (ruff with security rules) on the reviewed code and returns
    the issues it reports at the finding's location. Use it to check a finding before you
    decide how to validate it. It does not record a verdict, and mark_not_testable attaches
    these issues to its evidence by itself.

    Args:
        finding_id: Id of the finding, e.g. 'F3'.

    Returns:
        The issues near the finding's line (code, line, message), or an error.
    """
    result = _nearby_issues(finding_id, tool_context)
    if "error" in result:
        return {"finding_id": finding_id, **result}
    return {"finding_id": finding_id, "issues": [issue.model_dump() for issue in result["issues"]]}
