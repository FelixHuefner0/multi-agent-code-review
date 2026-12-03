"""Runs a Python test script against the reviewed files in an isolated sandbox.

Owner: Person 2 (Tools & Security). This is a minimal baseline.

The test code is written by an LLM and the reviewed code is untrusted, so the
default is a throw-away Docker container without network access and with
memory/CPU limits. SANDBOX=local runs the script directly on your machine:
only use that for quick experiments with code you trust.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from pydantic import BaseModel

from ..schemas import SourceFile

DOCKER_IMAGE = os.getenv("SANDBOX_IMAGE", "python:3.12-slim")
TIMEOUT_SECONDS = int(os.getenv("SANDBOX_TIMEOUT", "20"))
MAX_OUTPUT_CHARS = 2000
TEST_FILE = "sandbox_check.py"


class SandboxResult(BaseModel):
    exit_code: int
    output: str
    timed_out: bool = False


def _write_files(workdir: Path, files: list[SourceFile], test_code: str) -> None:
    for file in files:
        target = (workdir / file.path).resolve()
        if not target.is_relative_to(workdir.resolve()):
            raise ValueError(f"File path escapes the sandbox: {file.path!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file.content, encoding="utf-8")
    (workdir / TEST_FILE).write_text(test_code, encoding="utf-8")


def _command(workdir: Path) -> list[str]:
    if os.getenv("SANDBOX", "docker") == "local":
        return [sys.executable, TEST_FILE]
    return [
        "docker", "run", "--rm", "--network", "none", "--memory", "512m", "--cpus", "1",
        "-e", "PYTHONDONTWRITEBYTECODE=1", "-v", f"{workdir}:/work:ro", "-w", "/work",
        DOCKER_IMAGE, "timeout", str(TIMEOUT_SECONDS), "python", TEST_FILE,
    ]


def run_python(files: list[SourceFile], test_code: str) -> SandboxResult:
    """Copies the files into a fresh directory and runs `test_code` there."""
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        _write_files(workdir, files, test_code)
        try:
            completed = subprocess.run(
                _command(workdir), cwd=workdir, capture_output=True, text=True, check=False,
                timeout=TIMEOUT_SECONDS + 30,  # container start-up on top of the in-container limit
            )
        except subprocess.TimeoutExpired:
            return SandboxResult(exit_code=124, output="Timed out.", timed_out=True)
    output = (completed.stdout + completed.stderr)[-MAX_OUTPUT_CHARS:]
    return SandboxResult(exit_code=completed.returncode, output=output, timed_out=completed.returncode == 124)
