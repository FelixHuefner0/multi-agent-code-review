"""Command line interface.

    python -m code_review src/app.py src/utils.py --diff change.diff --description "Fix parser"
    python -m code_review src/app.py --json
"""

import argparse
import asyncio
from pathlib import Path

from .runner import review
from .schemas import ReviewRequest, SourceFile


def main() -> None:
    parser = argparse.ArgumentParser(prog="code_review", description="Multi-agent code review")
    parser.add_argument("files", nargs="+", type=Path, help="files to review (their current version)")
    parser.add_argument("--diff", type=Path, help="unified diff of the change")
    parser.add_argument("--description", default="", help="PR description or task specification")
    parser.add_argument("--json", action="store_true", help="print the review as JSON")
    args = parser.parse_args()

    request = ReviewRequest(
        files=[SourceFile(path=path.as_posix(), content=path.read_text(encoding="utf-8")) for path in args.files],
        diff=args.diff.read_text(encoding="utf-8") if args.diff else None,
        description=args.description,
    )
    result = asyncio.run(review(request))
    print(result.model_dump_json(indent=2) if args.json else result.to_markdown())


if __name__ == "__main__":
    main()
