"""The validator's tools. They write verdicts straight into the findings ledger.

Owner: Person 2 (Tools & Security). This is a minimal baseline.

The verdict comes from executing a test, not from the LLM's opinion:

    test passes                                        → refuted   (the claimed bug does not show up)
    test passes, but it expects an exception           → inconclusive (the exception may be the bug itself)
    AssertionError                                     → confirmed (the code gives a wrong result)
    other exception raised inside a reviewed file      → confirmed (the code crashes)
    other exception raised only in the test script     → inconclusive (the test itself is broken)
    syntax/import error in the test, or a timeout      → inconclusive
    network error (the Docker sandbox has no network)  → inconclusive
    test redefines a function/class of reviewed code   → not run, error to the validator
                                                         (it would check its copy, not the code)
    test catches every exception (except Exception)    → not run, error to the validator
                                                         (it passes whenever the code crashes)
    test reads the source (inspect.getsource)          → not run, error to the validator
                                                         (it checks text, not behaviour)
    test function is defined but never called          → not run, error to the validator
                                                         (nothing is checked, so it always passes)
    more than MAX_TEST_CALLS calls for one finding     → not run; the next call ends the validator

The tools take flat, typed arguments; ADK turns the signatures and docstrings
into JSON schemas (structured tool input). run_test used to take one nested
Pydantic model (BugCheck), but qwen3 then often dropped one closing brace of the
tool call. Ollama could not parse the call and discarded the whole answer
(MODEL_RETURNED_NO_CONTENT with empty parts), so run_test is flat now.

`static_analysis` is the exception: it only returns evidence (ruff issues at the
finding's line) for findings that cannot be tested, and records no verdict,
because static analysis has false positives.
"""

import ast
import re
import subprocess

from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

from .. import memory
from ..schemas import LedgerEntry, ReviewRequest, SourceFile, Validation
from .sandbox import run_python
from .static_analysis import run_ruff

# Errors that usually mean the generated test is broken, not the reviewed code.
_BROKEN_TEST_MARKERS = ("SyntaxError", "IndentationError", "ImportError", "ModuleNotFoundError")

# The Docker sandbox has no network (--network none): a network error says something
# about the sandbox, not about the reviewed code. Searched in the whole output, so a test
# that catches the error and then fails an assert is inconclusive too.
_NO_NETWORK_MARKERS = (
    "URLError", "gaierror", "Temporary failure in name resolution",
    "Network is unreachable", "ConnectionRefusedError",
)

# A traceback frame, e.g.  File "/work/shop/db.py", line 4, in find
_FRAME = re.compile(r'File "([^"]+)", line \d+')

# Static analysis issues this many lines above or below a finding still belong to it.
LINE_TOLERANCE = 2

# run_test calls per finding and round, refused tests included. Small models can repeat the
# same call forever (qwen3.5:9b did so more than 20 times in two runs). A useful test took
# at most 3 calls in our runs.
MAX_TEST_CALLS = 4
MAX_TOOL_CALLS_PER_FINDING = MAX_TEST_CALLS + 2
_TEST_CALLS = "run_test_calls"
_TOOL_CALLS = "validator_tool_calls"
_REFUSED_MARKS = "mark_not_testable_refusals"


def _crashed_in(output: str, paths: list[str]) -> bool:
    """True if a traceback frame in `output` belongs to one of the reviewed files.

    Distinguishes a crash in the reviewed code (a real bug) from a test that breaks
    in its own setup. Frames look like '/work/shop/db.py' in Docker and like
    'C:\\...\\tmp1234\\shop\\db.py' in the local sandbox, so paths are compared by
    their end. The leading '/' keeps 'test_db.py' from matching the reviewed 'db.py'.
    """
    frames = [frame.replace("\\", "/") for frame in _FRAME.findall(output)]
    return any(frame.endswith("/" + path) for frame in frames for path in paths)


def _top_level_names(source: str) -> set[str]:
    """Names of the functions and classes a module defines at its top level."""
    tree = ast.parse(source)
    return {node.name for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}


def _copied_definitions(files: list[SourceFile], test_code: str) -> list[tuple[str, str]]:
    """(name, path) of each function or class of the reviewed code that the test defines again.

    A test that checks its own copy says nothing about the reviewed code, yet its
    verdict would be recorded (and kept in long-term memory) as a fact. A test that
    does not parse is left to the sandbox, which makes it inconclusive.
    """
    try:
        in_test = _top_level_names(test_code)
    except SyntaxError:
        return []
    copied = set()
    for file in files:
        if not file.path.endswith(".py"):
            continue
        try:
            names = _top_level_names(file.content)
        except SyntaxError:
            continue
        copied |= {(name, file.path) for name in names & in_test}
    return sorted(copied)


_CATCH_ALL = {"Exception", "BaseException"}


def _catch_all_lines(test_code: str) -> list[int]:
    """Lines of `except:`, `except Exception` or `except BaseException` in the test.

    Such a test passes whenever the code crashes, for any reason, so it would turn a
    real bug into `refuted`. A test that does not parse is left to the sandbox.
    """
    try:
        tree = ast.parse(test_code)
    except SyntaxError:
        return []
    lines = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        caught = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
        if node.type is None or any(isinstance(c, ast.Name) and c.id in _CATCH_ALL for c in caught):
            lines.append(node.lineno)
    return sorted(lines)


# pytest.raises, unittest's assertRaises and contextlib.suppress.
_EXPECTS_EXCEPTION = {"raises", "assertRaises", "assertRaisesRegex", "suppress"}

EXPECTED_EXCEPTION_NOTE = (
    "The test passed, but it expects an exception, so it does not show whether that "
    "exception is the correct behaviour or the claimed bug."
)


def _expects_exception(test_code: str) -> bool:
    """True if the test catches or expects an exception, e.g. `except TypeError: pass`.

    Such a test is often inverted: it passes because the claimed crash happens, and the
    real bug would become `refuted`. The syntax cannot tell it apart from a correct test
    of a documented exception, so run_test makes a pass inconclusive.
    """
    try:
        tree = ast.parse(test_code)
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            return True
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            if name in _EXPECTS_EXCEPTION:
                return True
    return False


_READS_SOURCE = {"getsource", "getsourcelines"}


def _reads_source(test_code: str) -> bool:
    """True if the test uses inspect.getsource or inspect.getsourcelines.

    Such a test searches the text of the code, e.g. `assert "try:" in source`, so its
    verdict says nothing about what the code does. A test that does not parse is left to
    the sandbox.
    """
    try:
        tree = ast.parse(test_code)
    except SyntaxError:
        return False
    return any(
        (isinstance(node, ast.Attribute) and node.attr in _READS_SOURCE)
        or (isinstance(node, ast.alias) and node.name in _READS_SOURCE)     # from inspect import getsource
        for node in ast.walk(tree)
    )


def _uncalled_tests(test_code: str) -> list[str]:
    """Names of test functions that the script defines but never uses.

    Models write `def test_x(): ...` as for pytest, but the sandbox runs a plain script:
    the body never runs, the script passes and a real bug would become `refuted`.
    A test that does not parse is left to the sandbox.
    """
    try:
        tree = ast.parse(test_code)
    except SyntaxError:
        return []
    used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    return [
        node.name for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test") and node.name not in used
    ]


def _module(path: str) -> str:
    """Import name of a reviewed file: 'src/app.py' -> 'src.app'."""
    return path.removesuffix(".py").replace("/", ".")


def classify(exit_code: int, output: str, timed_out: bool, reviewed_paths: list[str]) -> str:
    """Turns the result of a test run into a verdict (see the table in the module docstring)."""
    if timed_out or any(marker in output for marker in _BROKEN_TEST_MARKERS + _NO_NETWORK_MARKERS):
        return "inconclusive"
    if exit_code == 0:
        return "refuted"
    lines = output.strip().splitlines()
    if lines and lines[-1].startswith("AssertionError"):
        return "confirmed"      # the code ran but gave a wrong result
    if _crashed_in(output, reviewed_paths):
        return "confirmed"      # the reviewed code itself raised
    return "inconclusive"       # the test broke before it reached the reviewed code


def _count_round_call(state_key: str, bucket: str, tool_context: ToolContext) -> int:
    """Count tool attempts independently for each review and rebuttal round."""
    current = [tool_context.invocation_id, tool_context.state.get(memory.DEBATE_ROUND, 0)]
    saved = tool_context.state.get(state_key) or {}
    counts = saved["counts"] if saved.get("round") == current else {}
    counts = {**counts, bucket: counts.get(bucket, 0) + 1}
    tool_context.state[state_key] = {"round": current, "counts": counts}
    return counts[bucket]


def limit_validator_tool_calls(*, tool: BaseTool, args: dict, tool_context: ToolContext) -> dict | None:
    """Stop the validator when its current batch has exhausted the tool budget."""
    pending = max(1, len(tool_context.state.get(memory.PENDING, [])))
    limit = MAX_TOOL_CALLS_PER_FINDING * pending
    if _count_round_call(_TOOL_CALLS, "total", tool_context) <= limit:
        return None
    tool_context.actions.skip_summarization = True
    return {"error": f"The validator reached its {limit}-call tool budget for this round."}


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
    calls = _count_round_call(_TEST_CALLS, finding_id, tool_context)
    if calls > MAX_TEST_CALLS + 1:
        # The model ignored the error below, so end its turn. check_validations makes
        # findings without a verdict inconclusive.
        tool_context.actions.skip_summarization = True
    if calls > MAX_TEST_CALLS:
        return {"finding_id": finding_id,
                "error": f"No more tests for {finding_id}: {MAX_TEST_CALLS} calls were made. If it has no "
                         "verdict yet, use mark_not_testable. Then go on with the next finding."}

    request = ReviewRequest.model_validate(tool_context.state[memory.REQUEST])
    copied = _copied_definitions(request.files, test_code)
    if copied:
        # Nothing is run or recorded: the validator can write a proper test. If it does
        # not, check_validations makes the finding inconclusive.
        names = ", ".join(f"{name} from {path}" for name, path in copied)
        imports = "; ".join(f"from {_module(path)} import {name}" for name, path in copied)
        return {"finding_id": finding_id,
                "error": f"The test redefines {names}. Import it instead ({imports}), "
                         "so the test checks the reviewed code, not a copy."}
    catch_alls = _catch_all_lines(test_code)
    if catch_alls:
        lines = ", ".join(map(str, catch_alls))
        return {"finding_id": finding_id,
                "error": f"The test catches every exception (line {lines}). A test must fail when "
                         "the bug is real: call the code without try/except, or catch only the "
                         "specific exception the correct code raises."}
    if _reads_source(test_code):
        return {"finding_id": finding_id,
                "error": "The test reads the source code instead of running it. Call the code and "
                         "check its result. If the finding cannot be shown by running the code, "
                         "use mark_not_testable."}
    uncalled = _uncalled_tests(test_code)
    if uncalled:
        return {"finding_id": finding_id,
                "error": f"The test never calls {', '.join(uncalled)}, so it checks nothing. The script is "
                         "not run by pytest: call the function at the end of the script, or write "
                         "the asserts without a function."}
    result = run_python(request.files, test_code)
    verdict = classify(result.exit_code, result.output, result.timed_out, [file.path for file in request.files])
    output = result.output
    if verdict == "refuted" and _expects_exception(test_code):
        verdict = "inconclusive"
        output = f"{output}\n{EXPECTED_EXCEPTION_NOTE}".strip()
    _store(tool_context, Validation(finding_id=finding_id, verdict=verdict, evidence=output[-500:]))
    return {"finding_id": finding_id, "verdict": verdict, "output": output}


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
        if _count_round_call(_REFUSED_MARKS, finding_id, tool_context) >= 2:
            tool_context.actions.skip_summarization = True
        return {
            "finding_id": finding_id, "verdict": validation["verdict"], "evidence": validation["evidence"],
            "error": f"{finding_id} already has a test verdict: {validation['verdict']}. It is kept.",
        }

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
