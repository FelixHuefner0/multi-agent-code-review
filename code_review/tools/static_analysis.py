"""Static analysis of the reviewed code with ruff.

Owner: Person 2 (Tools & Security).

Gives the validator evidence for findings that cannot be checked with a test,
e.g. an SQL injection that would need a real database. ruff runs its security
rules (S, ported from bandit), bugbear (B) and pyflakes (F). The result is only
evidence: static analysis has false positives, so it never sets a verdict.

ruff only parses the code and never executes it, so unlike the test sandbox
this needs no Docker container.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from pydantic import BaseModel

from ..schemas import SourceFile
from .workspace import write_files

RULES = "S,B,F"          # S = bandit (security), B = bugbear (likely bugs), F = pyflakes
TIMEOUT_SECONDS = 30


class StaticIssue(BaseModel):
    file: str
    line: int
    code: str
    message: str


def run_ruff(files: list[SourceFile]) -> list[StaticIssue]:
    """Runs ruff on the files and returns its issues, with paths as in the request.

    Raises subprocess.TimeoutExpired if ruff takes longer than TIMEOUT_SECONDS and
    subprocess.CalledProcessError if ruff itself fails. Code that does not parse is
    not an error: ruff reports it as an issue with code 'invalid-syntax'.
    """
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        write_files(workdir, files)
        # Run ruff on the working directory.
        #    --isolated:  ignore config files (ruff.toml, pyproject.toml). The reviewed code is
        #                 untrusted and could otherwise ship a config that disables rules.
        #    --exit-zero: findings are not an error. Exit code 1 then means ruff itself failed,
        #                 and check=True turns that into an exception.
        #    --no-cache:  do not write a .ruff_cache into the temporary directory.
        completed = subprocess.run(
            [
                # Keep the reviewed directory off Python's import path when starting Ruff.
                sys.executable, "-I", "-m", "ruff", "check", "--isolated", "--exit-zero", "--no-cache",
                "--select", RULES, "--output-format", "json", ".",
            ],
            cwd=workdir, capture_output=True, text=True, check=True, timeout=TIMEOUT_SECONDS,
        )

        # The JSON output is a list with one dict per issue, e.g.
        #    {"code": "S608", "message": "...", "location": {"row": 15, ...}, "filename": "C:\\...\\a.py"}
        raw_issues = json.loads(completed.stdout)
        issues = []
        for raw in raw_issues:
            static_issue = StaticIssue(
                file=Path(raw["filename"]).resolve().relative_to(workdir.resolve()).as_posix(),
                line=raw["location"]["row"],
                code=raw["code"],
                message=raw["message"],
            )
            issues.append(static_issue)
        return issues

