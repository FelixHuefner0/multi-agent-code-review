import argparse
import asyncio
import hashlib
import json
import subprocess
from contextlib import ExitStack
from functools import partial
from os import environ
from pathlib import Path
from textwrap import indent
from unittest.mock import patch

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.genai import types

from code_review.agent import root_agent
from code_review.agents.reviewer import reviewer
from code_review.config import MAX_CONTEXT_CHARS
from code_review.memory import CODE_CONTEXT, render_code_context
from code_review.runner import review
from code_review.schemas import CodeReview, FindingList, ReviewRequest, SourceFile
from code_review.tools import sandbox, validation_tools

from .cases import load_case_pairs
from .codex_model import CodexLlm, benchmark_validator_check
from .comparison import compare_pairs
from .development_humaneval import HUMANEVAL_CHECKS
from .pilot_checks import HUMANEVALFIX_ROUNDING

DEVELOPMENT_MANIFEST = Path(__file__).parent / "data" / "humanevalfix-python-dev.json"
DEFAULT_OUTPUT = Path("benchmark/results/humanevalfix-terra61-medium.json")
_WORKFLOW_CHECKS = {
    **HUMANEVAL_CHECKS,
    "humanevalfix-python-99": ("rounding", "Round half-integers away from zero", HUMANEVALFIX_ROUNDING),
}
_RUN_SANDBOX_IN_WSL = """
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

try:
    payload = json.load(sys.stdin)
    os.umask(0o022)
    with TemporaryDirectory(prefix="code-review-") as directory:
        # Keep the host parent private and make the bind mount readable by UID 65534.
        root = Path(directory).resolve() / "work"
        root.mkdir(mode=0o755)
        for source in payload["files"]:
            target = (root / source["path"]).resolve()
            if not target.is_relative_to(root):
                raise ValueError(f"Source file escapes the sandbox: {source['path']!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source["content"], encoding="utf-8")
        (root / payload["test_file"]).write_text(payload["test_code"], encoding="utf-8")
        command = sys.argv[1:]
        command[command.index("-v") + 1] = f"{root}:/work:ro"
        result = subprocess.run(command, check=False)
except (OSError, ValueError) as error:
    print(f"Validator staging failed: {error}", file=sys.stderr)
    raise SystemExit(125) from error
raise SystemExit(result.returncode)
"""


async def run_single_reviewer(
    request: ReviewRequest,
    model: BaseLlm,
    *,
    message: str = "Review the supplied change.",
) -> FindingList:
    context = render_code_context(request, MAX_CONTEXT_CHARS)
    instruction = reviewer.instruction.replace("{" + CODE_CONTEXT + "}", context)
    review_request = LlmRequest(
        model=model.model,
        contents=[types.Content(role="user", parts=[types.Part(text=message)])],
        config=types.GenerateContentConfig(system_instruction=instruction, response_schema=FindingList),
    )
    response_text = []
    async for response in model.generate_content_async(review_request):
        if response.content:
            response_text.extend(part.text for part in response.content.parts or [] if part.text is not None)
    return FindingList.model_validate_json("".join(response_text))


def _wsl_prefix(distribution: str) -> list[str]:
    return ["wsl.exe", "-d", distribution, "--exec"]


def _run_wsl_sandbox(files: list[SourceFile], test_code: str, distribution: str) -> sandbox.SandboxResult:
    # Send the case over stdin so both staging and the mount stay in the Linux filesystem.
    command = [
        "wsl.exe", "-d", distribution, "--cd", "/", "--exec", "python3", "-c", _RUN_SANDBOX_IN_WSL,
        *sandbox._command(Path("/unused")),
    ]
    payload = json.dumps({
        "files": [file.model_dump(mode="json") for file in files],
        "test_file": sandbox.TEST_FILE,
        "test_code": test_code,
    })
    try:
        completed = subprocess.run(
            command, input=payload, capture_output=True, encoding="utf-8", errors="replace",
            check=False, timeout=sandbox.TIMEOUT_SECONDS + 30,
        )
    except subprocess.TimeoutExpired as error:
        raise TimeoutError("The WSL validator did not complete before its outer timeout.") from error
    output = (completed.stdout + completed.stderr)[-sandbox.MAX_OUTPUT_CHARS:]
    return sandbox.SandboxResult(exit_code=completed.returncode, output=output, timed_out=completed.returncode == 124)


def _run_validator_test(
    files: list[SourceFile], test_code: str, *, wsl_distribution: str | None = None
) -> sandbox.SandboxResult:
    result = (
        _run_wsl_sandbox(files, test_code, wsl_distribution) if wsl_distribution else sandbox.run_python(files, test_code)
    )
    output = result.output.replace("\x00", "").strip().casefold()
    if result.exit_code in {125, 126, 127, 137} or (
        result.exit_code != 0 and output.startswith(("docker:", "wsl:", "error response from daemon"))
    ):
        raise RuntimeError(f"Validator sandbox could not execute the test (exit {result.exit_code}).")
    return result


def _as_validator_test(probe: str) -> str:
    # The evidence runner reports a label. The Validator requires an assertion exit status.
    return (
        "from contextlib import redirect_stdout\n"
        "from io import StringIO\n\n"
        "output = StringIO()\n"
        "with redirect_stdout(output):\n"
        f"{indent(probe.rstrip(), '    ')}\n"
        "status = output.getvalue().strip()\n"
        "if status not in {'passed', 'failed'}:\n"
        "    raise RuntimeError('Unexpected benchmark check output.')\n"
        "assert status == 'passed', 'Benchmark check failed.'\n"
    )


def _benchmark_settings(wsl_distribution: str | None) -> dict:
    docker_prefix = _wsl_prefix(wsl_distribution) if wsl_distribution else []
    sandbox_image = subprocess.check_output(
        [*docker_prefix, "docker", "image", "inspect", sandbox.DOCKER_IMAGE, "--format", "{{.Id}}"],
        text=True,
        timeout=45 if wsl_distribution else 15,
    ).strip()
    git_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    git_dirty = bool(subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"], text=True
    ).strip())
    return {
        "git_commit": git_commit,
        "sandbox": f"docker via WSL {wsl_distribution}" if wsl_distribution else "docker",
        "validator_test_source": "curated_humanevalfix_checks",
        "sandbox_image": sandbox.DOCKER_IMAGE,
        "sandbox_image_id": sandbox_image,
        "git_dirty": git_dirty,
        "manifest_sha256": hashlib.sha256(DEVELOPMENT_MANIFEST.read_bytes()).hexdigest(),
    }


def run(wsl_distribution: str | None) -> dict:
    settings = _benchmark_settings(wsl_distribution)
    pairs = load_case_pairs(DEVELOPMENT_MANIFEST)
    checks_by_request = {}
    for pair in pairs:
        if pair.id not in _WORKFLOW_CHECKS:
            continue
        _, description, probe = _WORKFLOW_CHECKS[pair.id]
        check = description, _as_validator_test(probe)
        for case in (pair.faulty, pair.corrected):
            checks_by_request[case.request.model_dump_json()] = check
    model = CodexLlm(model="gpt-6.1-terra", reasoning_effort="medium")

    async def single(request: ReviewRequest) -> FindingList:
        return await run_single_reviewer(request, model)

    async def workflow(request: ReviewRequest) -> CodeReview:
        check = checks_by_request.get(request.model_dump_json())
        if check is None:
            return await review(request)
        with benchmark_validator_check(*check):
            return await review(request)

    # The benchmark swaps models on the existing graph and reuses the normal workflow entry point.
    with ExitStack() as context:
        context.enter_context(patch.dict(environ, {"SANDBOX": "docker"}))
        context.enter_context(patch.object(
            validation_tools, "run_python", partial(_run_validator_test, wsl_distribution=wsl_distribution)
        ))
        for node in root_agent.graph.nodes:
            if hasattr(node, "model"):
                context.enter_context(patch.object(node, "model", model))
        result = asyncio.run(compare_pairs(
            pairs,
            single,
            workflow,
            model=model.model,
            reasoning_effort=model.reasoning_effort,
            git_commit=settings["git_commit"],
            max_context_chars=MAX_CONTEXT_CHARS,
        ))
    result["settings"].update(settings)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare both reviewer variants on the HumanEvalFix development pairs.")
    parser.add_argument("--wsl-distribution", help="Ubuntu WSL distribution running Docker on Windows.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = run(args.wsl_distribution)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Results saved to {args.output}")
    print(json.dumps({"coverage": result["coverage"], "aggregates": result["aggregates"]}, indent=2))


if __name__ == "__main__":
    main()
