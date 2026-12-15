import json
import os
import sys
from subprocess import CompletedProcess, TimeoutExpired, run

import pytest

from benchmark.cases import load_case_pairs
from benchmark.run_comparison import (
    _RUN_SANDBOX_IN_WSL,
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
        docker_command = command[9:]
        assert docker_command[:3] == ["docker", "run", "--rm"]
        assert docker_command[docker_command.index("--network") + 1] == "none"
        assert docker_command[docker_command.index("--user") + 1] == "65534:65534"
        assert "--read-only" in docker_command
        assert "cwd" not in kwargs
        payload = json.loads(kwargs["input"])
        assert payload["files"] == [source.model_dump()]
        assert payload["test_code"] == "assert True"
        return CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("benchmark.run_comparison.subprocess.run", docker_run)
    assert _run_wsl_sandbox([source], "assert True", "Ubuntu").exit_code == 0


@pytest.mark.skipif(os.name != "posix", reason="WSL staging uses POSIX file permissions")
def test_wsl_staging_allows_non_root_container_to_read_files():
    check_staging = """
import stat
import sys
from pathlib import Path

mount = sys.argv[2]
assert mount.endswith(":/work:ro")
root = Path(mount.removesuffix(":/work:ro"))
source = root / "package" / "reviewed.py"
test_file = root / sys.argv[3]
assert source.read_text(encoding="utf-8") == "answer = 2 + 2"
assert test_file.read_text(encoding="utf-8") == "assert 2 + 2 == 4"
assert stat.S_IMODE(root.parent.stat().st_mode) == 0o700
assert stat.S_IMODE(root.stat().st_mode) == 0o755
assert stat.S_IMODE(source.parent.stat().st_mode) == 0o755
assert stat.S_IMODE(source.stat().st_mode) == 0o644
assert stat.S_IMODE(test_file.stat().st_mode) == 0o644
"""
    payload = {
        "files": [{"path": "package/reviewed.py", "content": "answer = 2 + 2"}],
        "test_file": sandbox.TEST_FILE,
        "test_code": "assert 2 + 2 == 4",
    }
    staging = "import os\nos.umask(0o077)\n" + _RUN_SANDBOX_IN_WSL
    result = run(
        [sys.executable, "-c", staging, sys.executable, "-c", check_staging, "-v", "unused", sandbox.TEST_FILE],
        input=json.dumps(payload), capture_output=True, encoding="utf-8", check=False, timeout=10,
    )

    assert result.returncode == 0, result.stderr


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
