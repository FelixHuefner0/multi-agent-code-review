"""Validator tools and model configuration (no LLM, no Docker)."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from code_review import config, memory
from code_review.schemas import Finding, ReviewRequest, SourceFile
from code_review.tools import sandbox, validation_tools
from code_review.tools.sandbox import SandboxResult
from code_review.tools.validation_tools import classify, run_test

# Building blocks for sandbox output. The reviewed file in these cases is stats.py.
HEADER = "Traceback (most recent call last):\n"
TEST_FRAME = '  File "/work/sandbox_check.py", line 3, in <module>\n'
CODE_FRAME = '  File "/work/stats.py", line 2, in mean\n'
WINDOWS_CODE_FRAME = r'  File "C:\tmp\x\stats.py", line 2, in mean' + "\n"     # SANDBOX=local
LOOKALIKE_FRAME = '  File "/work/test_stats.py", line 1, in <module>\n'      # ends in stats.py


@pytest.mark.parametrize(
    ("exit_code", "output", "timed_out", "verdict"),
    [
        (0, "", False, "refuted"),
        # The code ran but gave a wrong result: always a real bug.
        (1, HEADER + TEST_FRAME + "AssertionError\n", False, "confirmed"),
        (1, HEADER + TEST_FRAME + "AssertionError: expected 80\n", False, "confirmed"),
        # The reviewed code itself raised: a real bug.
        (1, HEADER + TEST_FRAME + CODE_FRAME + "ZeroDivisionError: division by zero\n", False, "confirmed"),
        (1, HEADER + TEST_FRAME + WINDOWS_CODE_FRAME + "ZeroDivisionError: division by zero\n", False, "confirmed"),
        # The test broke before it reached the reviewed code, e.g. a bad INSERT in its setup.
        (1, HEADER + TEST_FRAME + 'sqlite3.OperationalError: near "Connor": syntax error\n', False, "inconclusive"),
        (1, HEADER + LOOKALIKE_FRAME + "ValueError: bad\n", False, "inconclusive"),
        (1, "", False, "inconclusive"),
        # As before: a broken test or a timeout.
        (1, HEADER + TEST_FRAME + "ModuleNotFoundError: No module named 'x'\n", False, "inconclusive"),
        (124, "", True, "inconclusive"),
        # The sandbox has no network: not the code's fault, even with a frame in the reviewed file.
        (1, HEADER + TEST_FRAME + CODE_FRAME
            + "urllib.error.URLError: <urlopen error [Errno -3] Temporary failure in name resolution>\n",
         False, "inconclusive"),
        (1, HEADER + CODE_FRAME + "socket.gaierror: [Errno -3] Temporary failure in name resolution\n"
            + "\nDuring handling of the above exception, another exception occurred:\n\n"
            + HEADER + TEST_FRAME + "AssertionError\n", False, "inconclusive"),
    ],
)
def test_verdict_comes_from_the_test_result(exit_code, output, timed_out, verdict):
    assert classify(exit_code, output, timed_out, ["stats.py"]) == verdict


# ── run_test refuses tests that copy the reviewed code ─────────────────────────

CALC = "def add(a, b):\n    return a - b\n\n\nclass Calculator:\n    pass\n"


@pytest.fixture
def sandbox_calls(monkeypatch):
    """Records each test the sandbox would run; every run passes."""
    calls = []

    def fake_run_python(files, test_code):
        calls.append(test_code)
        return SandboxResult(exit_code=0, output="")

    monkeypatch.setattr(validation_tools, "run_python", fake_run_python)
    return calls


def tool_context() -> SimpleNamespace:
    request = ReviewRequest(files=[SourceFile(path="pkg/calc.py", content=CALC)])
    finding = Finding(id="F1", file="pkg/calc.py", line=2, category="correctness", severity="high",
                      title="add subtracts", explanation="")
    return SimpleNamespace(state={memory.REQUEST: request.model_dump(),
                                  memory.LEDGER: memory.add_findings({}, [finding])},
                           invocation_id="review-1", actions=SimpleNamespace(skip_summarization=None))


@pytest.mark.parametrize(
    ("test_code", "copied"),
    [
        ("def add(a, b):\n    return a + b\n\nassert add(1, 2) == 3\n", "add"),
        ("class Calculator:\n    pass\n", "Calculator"),
    ],
)
def test_run_test_refuses_a_copy_of_the_reviewed_code(sandbox_calls, test_code, copied):
    context = tool_context()

    result = run_test("F1", test_code, context)

    assert f"from pkg.calc import {copied}" in result["error"]
    assert sandbox_calls == []                                        # nothing was run
    assert context.state[memory.LEDGER]["F1"]["validation"] is None   # nothing was recorded


@pytest.mark.parametrize(
    "test_code",
    [
        "from pkg.calc import add\nassert add(1, 2) == 3\n",
        "from pkg.calc import add\n\ndef check(a, b):\n    assert add(a, b) == a + b\n\ncheck(1, 2)\n",
        "from pkg.calc import add\n\nclass TestAdd:\n    def add(self):\n        assert add(1, 2) == 3\n",
        "def add(:\n",                       # does not parse: the sandbox makes it inconclusive
        "from pkg.calc import add\ntry:\n    add(None, 1)\nexcept TypeError:\n    pass\n",
    ],
    ids=["import", "helper with another name", "method with the same name", "syntax error",
         "specific exception"],
)
def test_run_test_runs_proper_tests(sandbox_calls, test_code):
    context = tool_context()

    result = run_test("F1", test_code, context)

    assert sandbox_calls == [test_code]
    assert result["verdict"] == context.state[memory.LEDGER]["F1"]["validation"]["verdict"]


@pytest.mark.parametrize(
    "handler",
    ["except:\n    pass",
     "except Exception:\n    pass",
     "except BaseException as e:\n    assert isinstance(e, BaseException)",
     "except (ValueError, Exception):\n    pass"],
)
def test_run_test_refuses_a_catch_all(sandbox_calls, handler):
    context = tool_context()
    test_code = f"from pkg.calc import add\n\ntry:\n    add(1, 2)\n{handler}\n"

    result = run_test("F1", test_code, context)

    assert "catches every exception (line 5)" in result["error"]
    assert sandbox_calls == []
    assert context.state[memory.LEDGER]["F1"]["validation"] is None


EXPECTS_EXCEPTION = "from pkg.calc import add\ntry:\n    add(None, 1)\nexcept TypeError:\n    pass\n"


@pytest.mark.parametrize(
    "test_code",
    [EXPECTS_EXCEPTION,
     "import pytest\nwith pytest.raises(TypeError):\n    add(None, 1)\n",
     "from pytest import raises\nwith raises(TypeError):\n    add(None, 1)\n",
     "import contextlib\nwith contextlib.suppress(TypeError):\n    add(None, 1)\n"],
    ids=["except", "pytest.raises", "raises", "suppress"],
)
def test_pass_with_an_expected_exception_is_inconclusive(sandbox_calls, test_code):
    """Such a test may pass because the claimed crash happens, so it must not refute the finding."""
    context = tool_context()

    result = run_test("F1", test_code, context)

    validation = context.state[memory.LEDGER]["F1"]["validation"]
    assert result["verdict"] == validation["verdict"] == "inconclusive"
    assert validation["evidence"] == validation_tools.EXPECTED_EXCEPTION_NOTE


def test_plain_assert_still_refutes(sandbox_calls):
    result = run_test("F1", "from pkg.calc import add\nassert add(1, 2) == 3\n", tool_context())

    assert result["verdict"] == "refuted"


def test_failing_test_with_an_expected_exception_still_confirms(monkeypatch):
    """The promised exception did not come: the test fails, so the bug is real."""
    failed = SandboxResult(exit_code=1, output=HEADER + TEST_FRAME + "AssertionError: no TypeError\n")
    monkeypatch.setattr(validation_tools, "run_python", lambda files, test_code: failed)

    assert run_test("F1", EXPECTS_EXCEPTION, tool_context())["verdict"] == "confirmed"


@pytest.mark.parametrize(
    "test_code",
    ["import inspect\nfrom pkg.calc import add\nassert 'try:' in inspect.getsource(add)\n",
     "from inspect import getsource as src\nfrom pkg.calc import add\nassert '+' in src(add)\n",
     "import inspect\nfrom pkg.calc import add\nassert len(inspect.getsourcelines(add)[0]) == 2\n"],
    ids=["getsource", "imported under another name", "getsourcelines"],
)
def test_run_test_refuses_to_read_the_source(sandbox_calls, test_code):
    """Text in the source is not behaviour, so it must not confirm or refute a finding."""
    context = tool_context()

    result = run_test("F1", test_code, context)

    assert "mark_not_testable" in result["error"]
    assert sandbox_calls == []
    assert context.state[memory.LEDGER]["F1"]["validation"] is None


@pytest.mark.parametrize(
    "test_code",
    ["from pkg.calc import add\n\ndef test_add():\n    assert add(1, 2) == 4\n",
     "from pkg.calc import add\n\nasync def test_add():\n    assert add(1, 2) == 4\n",
     ("from pkg.calc import add\n\ndef test_ok():\n    assert add(1, 2) == 3\n\n"
     "def test_add():\n    assert add(1, 2) == 4\n\ntest_ok()\n")],
    ids=["function", "async function", "only one of two is called"],
)
def test_run_test_refuses_a_test_that_is_never_called(sandbox_calls, test_code):
    """Its asserts never run, so the script passes and would refute a real bug."""
    context = tool_context()

    result = run_test("F1", test_code, context)

    assert "never calls test_add," in result["error"]
    assert sandbox_calls == []
    assert context.state[memory.LEDGER]["F1"]["validation"] is None


@pytest.mark.parametrize(
    "call",
    ["test_add()", "if __name__ == '__main__':\n    test_add()", "for test in [test_add]:\n    test()"],
    ids=["call", "main guard", "list of tests"],
)
def test_run_test_runs_a_test_function_that_is_called(sandbox_calls, call):
    test_code = f"from pkg.calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n\n{call}\n"

    assert run_test("F1", test_code, tool_context())["verdict"] == "refuted"


def test_run_test_calls_are_limited(sandbox_calls):
    context = tool_context()
    test_code = "from pkg.calc import add\nassert add(1, 2) == 3\n"
    limit = validation_tools.MAX_TEST_CALLS
    for _ in range(limit):
        run_test("F1", test_code, context)

    over = run_test("F1", test_code, context)
    assert "No more tests for F1" in over["error"]
    assert context.actions.skip_summarization is None       # the model may still react to the error

    run_test("F1", test_code, context)
    assert context.actions.skip_summarization is True       # it did not: the validator ends
    assert len(sandbox_calls) == limit


def test_refused_tests_count_as_calls(sandbox_calls):
    context = tool_context()
    for _ in range(validation_tools.MAX_TEST_CALLS):
        run_test("F1", "try:\n    pass\nexcept:\n    pass\n", context)

    assert "No more tests" in run_test("F1", "assert True", context)["error"]


@pytest.mark.parametrize("change", ["rebuttal round", "next review in the session"])
def test_call_limit_starts_again(sandbox_calls, change):
    context = tool_context()
    for _ in range(validation_tools.MAX_TEST_CALLS + 1):
        run_test("F1", "assert True", context)
    if change == "rebuttal round":
        context.state[memory.DEBATE_ROUND] = 1
    else:
        context.invocation_id = "review-2"

    assert "error" not in run_test("F1", "assert True", context)


def test_a_finding_can_be_tested_again(sandbox_calls):
    context = tool_context()
    test_code = "from pkg.calc import add\nassert add(1, 2) == 3\n"

    for _ in range(2):
        assert run_test("F1", test_code, context)["verdict"] == "refuted"

    assert len(sandbox_calls) == 2


def test_local_sandbox_runs_test_against_files(monkeypatch):
    monkeypatch.setenv("SANDBOX", "local")
    files = [SourceFile(path="pkg/calc.py", content="def add(a, b):\n    return a - b\n")]
    result = sandbox.run_python(files, "from pkg.calc import add\nassert add(1, 2) == 3\n")
    assert result.exit_code == 1 and "AssertionError" in result.output


def test_sandbox_rejects_paths_outside_workdir(monkeypatch):
    monkeypatch.setenv("SANDBOX", "local")
    with pytest.raises(ValueError):
        sandbox.run_python([SourceFile(path="../evil.py", content="")], "")


def test_docker_command_is_hardened(monkeypatch):
    # Behaviour with a real container: tests/test_sandbox_docker.py (pytest -m docker).
    monkeypatch.setenv("SANDBOX", "docker")
    command = sandbox._command(Path("/x"))
    flags = command[: command.index(sandbox.DOCKER_IMAGE)]    # docker run options only

    def value(flag: str) -> str:
        return flags[flags.index(flag) + 1]

    assert value("--network") == "none"
    assert value("--user") == "65534:65534"
    assert value("--cap-drop") == "ALL"
    assert value("--security-opt") == "no-new-privileges"
    assert value("--pids-limit") == "64"
    assert value("--tmpfs").startswith("/tmp:")
    assert "--read-only" in flags
    assert value("-v").endswith(":/work:ro")


def test_role_specific_model_overrides_global(monkeypatch):
    monkeypatch.setenv("MODEL", "openai/global-model")
    monkeypatch.setenv("LLM_API_BASE", "https://proxy.example/v1")
    monkeypatch.setenv("REVIEWER_MODEL", "ollama_chat/qwen3:14b")
    monkeypatch.setenv("REVIEWER_API_BASE", "http://localhost:11434")

    assert config.get_model("supervisor").model == "openai/global-model"
    reviewer = config.get_model("reviewer")
    assert reviewer.model == "ollama_chat/qwen3:14b"
    assert reviewer._additional_args["api_base"] == "http://localhost:11434"


def test_reasoning_effort_is_set_only_when_given():
    assert config.get_model("validator", reasoning_effort="none")._additional_args["reasoning_effort"] == "none"
    assert "reasoning_effort" not in config.get_model("reviewer")._additional_args


def test_validator_runs_without_thinking():
    # Thinking made qwen3 skip its tool calls (see agents/validator.py).
    from code_review.agents.validator import validator

    assert validator.model._additional_args["reasoning_effort"] == "none"


def test_validator_tools_take_flat_arguments():
    # A nested argument made qwen3 write tool calls with a missing closing brace
    # (see tools/validation_tools.py), so every tool argument is a plain value.
    import inspect

    from code_review.agents.validator import validator

    for tool in validator.tools:
        for name, parameter in inspect.signature(tool).parameters.items():
            if name != "tool_context":
                assert parameter.annotation in (str, int, float, bool), (tool.__name__, name)
