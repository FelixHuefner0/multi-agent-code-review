"""Writes the files under review into a working directory.

Owner: Person 2 (Tools & Security).
Shared by the sandbox (runs tests) and the static analysis (only reads the code).
The file paths come from the review request, i.e. from untrusted input, so every
path is checked to stay inside the working directory (no '../' path traversal).
"""
from pathlib import Path

from ..schemas import SourceFile


def write_files(workdir: Path, files: list[SourceFile]) -> None:
    """Writes each file below `workdir`; raises ValueError if a path escapes it."""
    for file in files:
        target = (workdir / file.path).resolve()
        if not target.is_relative_to(workdir.resolve()):
            raise ValueError(f"File path escapes the working directory: {file.path!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file.content, encoding="utf-8")