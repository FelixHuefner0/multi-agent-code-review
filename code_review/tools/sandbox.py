"""Runs a Python test script against the reviewed files in an isolated sandbox.

Owner: Person 2 (Tools & Security). This is a minimal baseline.

The test code is written by an LLM and the reviewed code is untrusted, so the
default is a throw-away Docker container without network access, with
memory/CPU/process limits, a read-only filesystem, no capabilities and a
non-root user. The model does write attack code: in session 6df7003d a test
sent "'; rm -rf /" through the shell injection under review.
SANDBOX=local runs the script directly on your machine: only use that for
quick experiments with code you trust.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from pydantic import BaseModel

from ..schemas import SourceFile
from .workspace import write_files

DOCKER_IMAGE = os.getenv("SANDBOX_IMAGE", "python:3.12-slim")
TIMEOUT_SECONDS = int(os.getenv("SANDBOX_TIMEOUT", "20"))
MAX_OUTPUT_CHARS = 2000
TEST_FILE = "sandbox_check.py"


class SandboxResult(BaseModel):
    exit_code: int
    output: str
    timed_out: bool = False


def _command(workdir: Path) -> list[str]:
    if os.getenv("SANDBOX", "docker") == "local":
        return [sys.executable, TEST_FILE]
    return [
        "docker", "run", "--rm",
        "--quiet",                            # pull progress would push the test result out of the evidence
        "--network", "none",                  # no downloads, no data leaving the container
        "--memory", "512m", "--cpus", "1",
        "--pids-limit", "64",                 # stops fork bombs
        "--read-only",                        # e.g. 'rm -rf /' fails instead of wiping the container
        "--tmpfs", "/tmp:rw,size=64m",        # small writable space for tests that need temp files
        "--user", "65534:65534",              # 'nobody' instead of root
        "--cap-drop", "ALL",                  # no Linux capabilities (raw sockets, chown, ...)
        "--security-opt", "no-new-privileges",  # no way back to root through setuid programs
        "-e", "HOME=/tmp",                    # 'nobody' has no home directory
        "-e", "PYTHONDONTWRITEBYTECODE=1",
        "-v", f"{workdir}:/work:ro", "-w", "/work",
        # Everything after the image is the command inside the container.
        DOCKER_IMAGE, "timeout", str(TIMEOUT_SECONDS), "python", TEST_FILE,
    ]


def run_python(files: list[SourceFile], test_code: str) -> SandboxResult:
    """Copies the files into a fresh directory and runs `test_code` there."""
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        # On Linux the temp directory is created with 0700, so 'nobody' in the container
        # could not read the files. Docker Desktop (Windows/Mac) does not need this.
        workdir.chmod(0o755)
        write_files(workdir, files)
        (workdir / TEST_FILE).write_text(test_code, encoding="utf-8")
        try:
            completed = subprocess.run(
                _command(workdir), cwd=workdir, capture_output=True, text=True, check=False,
                timeout=TIMEOUT_SECONDS + 30,  # container start-up on top of the in-container limit
            )
        except subprocess.TimeoutExpired:
            return SandboxResult(exit_code=124, output="Timed out.", timed_out=True)
    output = (completed.stdout + completed.stderr)[-MAX_OUTPUT_CHARS:]
    return SandboxResult(exit_code=completed.returncode, output=output, timed_out=completed.returncode == 124)
