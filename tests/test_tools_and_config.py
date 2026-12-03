"""Validator tools and model configuration (no LLM, no Docker)."""

import pytest

from code_review import config
from code_review.schemas import SourceFile
from code_review.tools import sandbox
from code_review.tools.validation_tools import classify


@pytest.mark.parametrize(
    ("exit_code", "output", "timed_out", "verdict"),
    [
        (0, "", False, "refuted"),
        (1, "AssertionError", False, "confirmed"),
        (1, "ZeroDivisionError: division by zero", False, "confirmed"),
        (1, "ModuleNotFoundError: No module named 'x'", False, "inconclusive"),
        (124, "", True, "inconclusive"),
    ],
)
def test_verdict_comes_from_the_test_result(exit_code, output, timed_out, verdict):
    assert classify(exit_code, output, timed_out) == verdict


def test_local_sandbox_runs_test_against_files(monkeypatch):
    monkeypatch.setenv("SANDBOX", "local")
    files = [SourceFile(path="pkg/calc.py", content="def add(a, b):\n    return a - b\n")]
    result = sandbox.run_python(files, "from pkg.calc import add\nassert add(1, 2) == 3\n")
    assert result.exit_code == 1 and "AssertionError" in result.output


def test_sandbox_rejects_paths_outside_workdir(monkeypatch):
    monkeypatch.setenv("SANDBOX", "local")
    with pytest.raises(ValueError):
        sandbox.run_python([SourceFile(path="../evil.py", content="")], "")


def test_role_specific_model_overrides_global(monkeypatch):
    monkeypatch.setenv("MODEL", "openai/global-model")
    monkeypatch.setenv("LLM_API_BASE", "https://proxy.example/v1")
    monkeypatch.setenv("REVIEWER_MODEL", "ollama_chat/qwen3:14b")
    monkeypatch.setenv("REVIEWER_API_BASE", "http://localhost:11434")

    assert config.get_model("supervisor").model == "openai/global-model"
    reviewer = config.get_model("reviewer")
    assert reviewer.model == "ollama_chat/qwen3:14b"
    assert reviewer._additional_args["api_base"] == "http://localhost:11434"
