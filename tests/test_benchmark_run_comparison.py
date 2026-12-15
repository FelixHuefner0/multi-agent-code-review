import json
from subprocess import CompletedProcess, TimeoutExpired

import pytest

from benchmark.cases import load_case_pairs
from benchmark.run_comparison import (
    DEVELOPMENT_MANIFEST,
    _run_validator_test,
    _run_wsl_sandbox,
    run_single_reviewer,
)
from code_review.config import MAX_CONTEXT_CHARS
from code_review.memory import render_code_context
from code_review.schemas import FindingList
from code_review.tools import sandbox
from tests.conftest import ScriptedLlm, text


@pytest.mark.asyncio
async def test_single_reviewer_uses_the_workflow_code_context():
    request = load_case_pairs(DEVELOPMENT_MANIFEST)[0].faulty.request
    model = ScriptedLlm(turns=[text({"findings": []})])

    result = await run_single_reviewer(request, model)

    assert result.findings == []
    assert model.requests[0].config.response_schema is FindingList
    assert render_code_context(request, MAX_CONTEXT_CHARS) in model.requests[0].config.system_instruction


def test_wsl_sandbox_sends_code_over_stdin_and_keeps_docker_flags(monkeypatch):
    monkeypatch.setenv("SANDBOX", "docker")
    source = load_case_pairs(DEVELOPMENT_MANIFEST)[0].faulty.request.files[0]

    def docker_run(command, **kwargs):
        assert command[:8] == ["wsl.exe", "-d", "Ubuntu", "--cd", "/", "--exec", "python3", "-c"]
        assert command[9:15] == ["docker", "run", "--rm", "--network", "none", "--memory"]
        assert "cwd" not in kwargs
        payload = json.loads(kwargs["input"])
        assert payload["files"] == [source.model_dump()]
        assert payload["test_code"] == "assert True"
        return CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("benchmark.run_comparison.subprocess.run", docker_run)
    assert _run_wsl_sandbox([source], "assert True", "Ubuntu").exit_code == 0


@pytest.mark.parametrize(
    ("code", "output"),
    [(125, ""), (126, ""), (127, ""), (137, ""), (1, "Error response from daemon: bind failed")],
)
def test_infrastructure_errors_do_not_become_confirmed_findings(monkeypatch, code, output):
    monkeypatch.setattr(sandbox, "run_python", lambda *_: sandbox.SandboxResult(exit_code=code, output=output))

    with pytest.raises(RuntimeError, match="Validator sandbox could not execute the test"):
        _run_validator_test([], "")


def test_failed_assertion_still_reaches_the_validator(monkeypatch):
    result = sandbox.SandboxResult(exit_code=1, output="AssertionError")
    monkeypatch.setattr(sandbox, "run_python", lambda *_: result)

    assert _run_validator_test([], "") is result


def test_wsl_sandbox_reports_outer_process_timeout_as_a_run_failure(monkeypatch):
    monkeypatch.setenv("SANDBOX", "docker")

    def timed_out(command, **kwargs):
        raise TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr("benchmark.run_comparison.subprocess.run", timed_out)
    with pytest.raises(TimeoutError, match="outer timeout"):
        _run_wsl_sandbox([], "assert True", "Ubuntu")


def test_completed_container_timeout_is_a_validator_result(monkeypatch):
    monkeypatch.setenv("SANDBOX", "docker")
    monkeypatch.setattr(
        "benchmark.run_comparison.subprocess.run",
        lambda command, **_: CompletedProcess(command, 124, stdout="", stderr=""),
    )

    assert _run_wsl_sandbox([], "assert True", "Ubuntu").timed_out
