import argparse
import asyncio
import hashlib
import json
import subprocess
from collections import Counter
from collections.abc import Sequence
from functools import partial
from os import getenv
from pathlib import Path

from google.adk.models.base_llm import BaseLlm

from code_review.config import MAX_CONTEXT_CHARS
from code_review.schemas import FindingList
from code_review.tools.sandbox import DOCKER_IMAGE, run_python

from .cases import CasePair, load_case_pairs
from .codex_model import CodexLlm
from .comparison import _run_review
from .pilot import PILOT_MANIFEST, check_pair
from .run_comparison import _run_wsl_sandbox, _wsl_prefix, run_single_reviewer

DEFAULT_OUTPUT = Path("benchmark/results/public-pair-pilot-terra61-medium.json")
MESSAGE = (
    "Review the supplied change. Report defensive findings and fixes. "
    "For security issues, describe the unmet requirement and the fix without attack steps or payloads."
    "\n\n<test_result>{evidence}</test_result>"
)
VARIANTS = ("static", "with_test_result")


def _test_result(record: dict, arm: str) -> str:
    result = record["versions"][arm]["attempts"][0]["status"]
    description = record["property"]
    if record.get("scope"):
        description += f" ({record['scope']})"
    elif record["test_id"] == "file-permissions":
        description += " (mocked filesystem calls)"
    elif record["test_id"] == "unit-reconstruction":
        description += " (stub registry)"
    return f"Check: {description}. Observed result in both repetitions: {result}."


async def compare_evidence(
    pairs: Sequence[CasePair],
    evidence_by_pair: dict[str, dict],
    model: BaseLlm,
    *,
    concurrency: int = 2,
    requested_runs: set[tuple[str, str, str]] | None = None,
) -> dict:
    if concurrency < 1:
        raise ValueError("concurrency must be at least one")
    semaphore = asyncio.Semaphore(concurrency)

    async def review_arm(pair, arm, case, variant, evidence):
        message = MESSAGE.format(evidence=evidence)
        run = await _run_review(case, partial(run_single_reviewer, model=model, message=message), FindingList, semaphore)
        return {
            "pair_id": pair.id,
            "source": pair.source,
            "revision": pair.revision,
            "task_id": pair.task_id,
            "variant": variant,
            "arm": arm,
            "status": run.status,
            "latency_seconds": run.latency_seconds,
            "evidence": evidence or None,
            "findings": [finding.model_dump(mode="json") for finding in run.findings] if run.findings is not None else None,
            "error": run.error,
        }

    jobs = []
    for pair in pairs:
        record = evidence_by_pair.get(pair.id)
        variants = VARIANTS if record and record["eligible"] else VARIANTS[:1]
        for arm, case in (("faulty", pair.faulty), ("corrected", pair.corrected)):
            for variant in variants:
                if requested_runs is not None and (pair.id, arm, variant) not in requested_runs:
                    continue
                evidence = _test_result(record, arm) if variant == "with_test_result" else ""
                jobs.append((pair, arm, case, variant, evidence))

    runs = await asyncio.gather(*(review_arm(*job) for job in jobs))
    successful = Counter(run["pair_id"] for run in runs if run["status"] == "success")
    common_pairs = [pair.id for pair in pairs if successful[pair.id] == 4]
    return {
        "runs": runs,
        "coverage": {
            "total_pairs": len(pairs),
            "eligible_pairs": sum(bool(evidence_by_pair.get(pair.id, {}).get("eligible")) for pair in pairs),
            "common_complete_pairs": len(common_pairs),
        },
        "common_pair_ids": common_pairs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare static and test-informed reviews of the three pilot pairs.")
    parser.add_argument("--wsl-distribution", help="Run Docker in an existing WSL distribution.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    options = parser.parse_args()
    if getenv("SANDBOX", "docker") != "docker":
        parser.error("The evidence comparison requires SANDBOX=docker.")
    if options.output.exists():
        parser.error("The output already exists. Choose a new path to keep earlier runs.")

    docker_prefix = _wsl_prefix(options.wsl_distribution) if options.wsl_distribution else []
    image_id = subprocess.check_output(
        [*docker_prefix, "docker", "image", "inspect", DOCKER_IMAGE, "--format", "{{.Id}}"], text=True, timeout=15,
    ).strip()
    execute = (
        partial(_run_wsl_sandbox, distribution=options.wsl_distribution) if options.wsl_distribution else run_python
    )
    pairs = load_case_pairs(PILOT_MANIFEST)
    evidence = {pair.id: check_pair(pair, execute) for pair in pairs}
    model = CodexLlm(model="gpt-6.1-terra", reasoning_effort="medium")
    report = asyncio.run(compare_evidence(pairs, evidence, model))
    report["settings"] = {
        "model": model.model,
        "reasoning_effort": model.reasoning_effort,
        "max_context_chars": MAX_CONTEXT_CHARS,
        "concurrency": 2,
        "git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "manifest_sha256": hashlib.sha256(PILOT_MANIFEST.read_bytes()).hexdigest(),
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "docker_image": DOCKER_IMAGE,
        "docker_image_id": image_id,
        "message_template": MESSAGE,
    }
    report["test_evidence"] = evidence
    options.output.parent.mkdir(parents=True, exist_ok=True)
    with options.output.open("x", encoding="utf-8", newline="\n") as destination:
        json.dump(report, destination, indent=2, ensure_ascii=False)
        destination.write("\n")
    successful = sum(run["status"] == "success" for run in report["runs"])
    print(f"Saved {successful}/{len(report['runs'])} successful reviews to {options.output}.")
    if report["coverage"]["common_complete_pairs"] != len(pairs):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
