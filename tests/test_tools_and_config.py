"""Validator tools and model configuration (no LLM, no Docker)."""

from pathlib import Path

import pytest

from code_review import config
from code_review.schemas import SourceFile
from code_review.tools import sandbox
from code_review.tools.validation_tools import classify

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
    ],
)
def test_verdict_comes_from_the_test_result(exit_code, output, timed_out, verdict):
    assert classify(exit_code, output, timed_out, ["stats.py"]) == verdict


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
