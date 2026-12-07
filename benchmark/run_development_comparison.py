import argparse
import asyncio
import hashlib
import json
import subprocess
from functools import partial
from os import getenv
from pathlib import Path

from code_review.config import MAX_CONTEXT_CHARS
from code_review.tools.sandbox import DOCKER_IMAGE, run_python

from .cases import CasePair
from .codex_model import CodexLlm
from .development_cweval import CWEVAL_CHECK_SCOPES, CWEVAL_CHECKS, load_cweval_pairs
from .development_humaneval import HUMANEVAL_CHECKS, load_humaneval_pairs
from .development_swr import SWR_CHECKS, load_swr_pairs
from .pilot import CHECKS, PILOT_MANIFEST, SandboxRunner, check_pair
from .run_comparison import _run_wsl_sandbox, _wsl_prefix
from .run_evidence_comparison import MESSAGE, compare_evidence

PROFILES = (("gpt-6.1-terra", "medium"), ("gpt-5.6-luna", "low"), ("gpt-6-luna", "low"))
OUTPUT_DIR = Path("benchmark/results/public-pair-development")
SPLIT = PILOT_MANIFEST.with_name("public-pair-splits.json")
CONCURRENCY_PER_MODEL = 3


def load_development_pairs() -> list[CasePair]:
    split = json.loads(SPLIT.read_bytes())["development"]
    pairs = load_humaneval_pairs() + load_cweval_pairs() + load_swr_pairs()
    by_id = {pair.id: pair for pair in pairs}
    if len(pairs) != len(split) or by_id.keys() != {entry["id"] for entry in split}:
        raise ValueError("Materialized pairs must match the complete fixed development split.")
    for entry in split:
        pair = by_id[entry["id"]]
        if (pair.source, pair.task_id, pair.revision) != (entry["source"], entry["task_id"], entry["corrected"]["revision"]):
            raise ValueError(f"Provenance differs from the fixed split for {pair.id}.")
    return [by_id[entry["id"]] for entry in split]


def collect_evidence(
    pairs: list[CasePair], execute: SandboxRunner, *, checks: dict[str, tuple[str, str, str]] | None = None
) -> dict[str, dict]:
    if checks is None:
        checks = CHECKS | HUMANEVAL_CHECKS | CWEVAL_CHECKS | SWR_CHECKS
    evidence = {}
    for pair in pairs:
        if pair.id in checks:
            result = check_pair(pair, execute, check=checks[pair.id])
            if result["test_id"] in CWEVAL_CHECK_SCOPES:
                result["scope"] = CWEVAL_CHECK_SCOPES[result["test_id"]]
        else:
            result = {
                "pair_id": pair.id,
                "source": pair.source,
                "eligible": False,
                "reason": "No vetted defensive runtime check for this pair in this run.",
            }
        evidence[pair.id] = result
    return evidence


def _save(path: Path, data: dict) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as destination:
        json.dump(data, destination, indent=2, ensure_ascii=False)
        destination.write("\n")


async def run_development(pairs: list[CasePair], evidence: dict[str, dict], settings: dict, output: Path) -> bool:
    async def run_profile(model_id: str, effort: str) -> bool:
        model = CodexLlm(model=model_id, reasoning_effort=effort)
        report = await compare_evidence(pairs, evidence, model, concurrency=CONCURRENCY_PER_MODEL)
        report["settings"] = {**settings, "model": model_id, "reasoning_effort": effort}
        path = output / f"{model_id}-{effort}.json"
        _save(path, report)
        successful = sum(run["status"] == "success" for run in report["runs"])
        print(f"{model_id} {effort}: {successful}/{len(report['runs'])} successful reviews. Saved {path}.", flush=True)
        return successful == len(report["runs"])

    return all(await asyncio.gather(*(run_profile(model, effort) for model, effort in PROFILES)))


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare three fixed Codex profiles on the development split.")
    parser.add_argument("--wsl-distribution", help="Run Docker in an existing WSL distribution.")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    options = parser.parse_args()
    if getenv("SANDBOX", "docker") != "docker":
        parser.error("The evidence comparison requires SANDBOX=docker.")
    if options.output_dir.exists():
        parser.error("Choose a new output directory to keep the previous run.")

    pairs = load_development_pairs()
    docker_prefix = _wsl_prefix(options.wsl_distribution) if options.wsl_distribution else []
    image_id = subprocess.check_output(
        [*docker_prefix, "docker", "image", "inspect", DOCKER_IMAGE, "--format", "{{.Id}}"], text=True, timeout=15,
    ).strip()
    execute = (
        partial(_run_wsl_sandbox, distribution=options.wsl_distribution) if options.wsl_distribution else run_python
    )
    evidence = collect_evidence(pairs, execute)
    eligible = sum(record["eligible"] for record in evidence.values())
    print(f"Prepared {len(pairs)} fixed development pairs. {eligible} pairs have reproducible test evidence.", flush=True)

    inputs = [pair.model_dump(mode="json") for pair in pairs]
    options.output_dir.mkdir(parents=True, exist_ok=False)
    _save(options.output_dir / "inputs.json", {"pairs": inputs, "test_evidence": evidence})
    settings = {
        "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "inputs_sha256": hashlib.sha256((options.output_dir / "inputs.json").read_bytes()).hexdigest(),
        "manifest_sha256": hashlib.sha256(SPLIT.read_bytes()).hexdigest(),
        "max_context_chars": MAX_CONTEXT_CHARS,
        "message_template": MESSAGE,
        "docker_image": DOCKER_IMAGE,
        "docker_image_id": image_id,
        "concurrency_per_model": CONCURRENCY_PER_MODEL,
    }
    if not asyncio.run(run_development(pairs, evidence, settings, options.output_dir)):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
