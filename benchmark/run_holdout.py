import argparse
import asyncio
import hashlib
import json
import subprocess
from collections import Counter
from functools import partial
from os import getenv
from pathlib import Path
from typing import Self

from pydantic import BaseModel, model_validator

from code_review.agents.reviewer import reviewer
from code_review.config import MAX_CONTEXT_CHARS
from code_review.memory import render_code_context
from code_review.tools.sandbox import DOCKER_IMAGE, run_python

from .cases import CasePair
from .codex_model import CodexLlm
from .holdout_cweval import load_cweval_holdout
from .holdout_humaneval import HUMANEVAL_HOLDOUT_CHECKS, load_humaneval_holdout
from .holdout_swr import SWR_HOLDOUT_CHECKS, load_swr_holdout
from .run_comparison import _run_wsl_sandbox, _wsl_prefix
from .run_development_comparison import SPLIT, collect_evidence
from .run_evidence_comparison import MESSAGE, VARIANTS, compare_evidence

PROFILES = ("gpt-5.6-luna", "gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol")
REASONING = "low"
OUTPUT_DIR = Path("benchmark/results/public-pair-holdout")
CONCURRENCY_PER_PAIR = 2


class FrozenInputs(BaseModel):
    pairs: list[CasePair]
    test_evidence: dict[str, dict]

    @model_validator(mode="after")
    def validate_coverage(self) -> Self:
        ids = {pair.id for pair in self.pairs}
        if len(self.pairs) != len(ids) or ids != self.test_evidence.keys():
            raise ValueError("Every unique pair must have exactly one evidence record.")
        return self


def load_holdout_pairs() -> list[CasePair]:
    manifest = json.loads(SPLIT.read_bytes())
    pairs = load_humaneval_holdout() + load_cweval_holdout() + load_swr_holdout()
    by_id = {pair.id: pair for pair in pairs}
    holdout = manifest["test"]
    if len(holdout) != len(pairs) or by_id.keys() != {entry["id"] for entry in holdout}:
        raise ValueError("Materialized pairs must match the complete fixed holdout split.")
    if by_id.keys() & {entry["id"] for entry in manifest["development"]}:
        raise ValueError("Holdout and development pairs overlap.")
    for entry in holdout:
        pair = by_id[entry["id"]]
        if (pair.source, pair.task_id, pair.revision) != (entry["source"], entry["task_id"], entry["corrected"]["revision"]):
            raise ValueError(f"Provenance differs from the fixed split for {pair.id}.")
        for version in (pair.faulty, pair.corrected):
            if "(omitted:" in render_code_context(version.request, MAX_CONTEXT_CHARS):
                raise ValueError(f"The review context budget omits part of {pair.id}.")
    return [by_id[entry["id"]] for entry in holdout]


def _write_json(path: Path, payload: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    temporary.replace(path)


def _frozen_prompt(reasoning_effort: str = REASONING) -> dict:
    return {
        "manifest_sha256": hashlib.sha256(SPLIT.read_bytes()).hexdigest(),
        "reviewer_instruction": reviewer.instruction,
        "message_template": MESSAGE,
        "max_context_chars": MAX_CONTEXT_CHARS,
        "profiles": list(PROFILES),
        "reasoning_effort": reasoning_effort,
    }


def prepare_inputs(output: Path, wsl_distribution: str | None) -> tuple[FrozenInputs, dict]:
    pairs = load_holdout_pairs()
    docker_prefix = _wsl_prefix(wsl_distribution) if wsl_distribution else []
    image_id = subprocess.check_output(
        [*docker_prefix, "docker", "image", "inspect", DOCKER_IMAGE, "--format", "{{.Id}}"], text=True, timeout=15,
    ).strip()
    execute = partial(_run_wsl_sandbox, distribution=wsl_distribution) if wsl_distribution else run_python
    checks = HUMANEVAL_HOLDOUT_CHECKS | SWR_HOLDOUT_CHECKS
    evidence = collect_evidence(pairs, execute, checks=checks)
    inputs = FrozenInputs(pairs=pairs, test_evidence=evidence)
    output.mkdir(parents=True, exist_ok=False)
    _write_json(output / "inputs.json", inputs.model_dump(mode="json"))
    settings = {
        **_frozen_prompt(),
        "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "inputs_sha256": hashlib.sha256((output / "inputs.json").read_bytes()).hexdigest(),
        "docker_image": DOCKER_IMAGE,
        "docker_image_id": image_id,
    }
    _write_json(output / "settings.json", settings)
    return inputs, settings


def load_frozen(output: Path) -> tuple[FrozenInputs, dict]:
    data = (output / "inputs.json").read_bytes()
    settings = json.loads((output / "settings.json").read_bytes())
    if hashlib.sha256(data).hexdigest() != settings["inputs_sha256"]:
        raise ValueError("The saved inputs differ from the frozen snapshot.")
    effort = settings["reasoning_effort"]
    if effort not in ("low", "high") or any(settings[key] != value for key, value in _frozen_prompt(effort).items()):
        raise ValueError("The split, reviewer prompt, context budget or model profiles changed after the run started.")
    return FrozenInputs.model_validate_json(data), settings


async def run_holdout(
    inputs: FrozenInputs,
    settings: dict,
    output: Path,
    pair_concurrency: int,
    *,
    retry_errors: bool = False,
    static_baseline: dict[tuple[str, str], list[dict]] | None = None,
) -> bool:
    checkpoint_dir = output / "checkpoints"
    checkpoint_dir.mkdir(exist_ok=True)
    effort = settings.get("reasoning_effort", REASONING)
    timeout = settings.get("review_timeout_seconds", 90)
    models = {profile: CodexLlm(model=profile, reasoning_effort=effort, timeout_seconds=timeout) for profile in PROFILES}
    counts = Counter()
    limit = asyncio.Semaphore(pair_concurrency)

    async def review_pair(profile: str, pair: CasePair) -> list[dict]:
        checkpoint = checkpoint_dir / f"{profile}--{pair.id}.json"
        eligible = inputs.test_evidence[pair.id]["eligible"]
        variants = VARIANTS if eligible else VARIANTS[:1]
        expected = {(pair.id, arm, variant) for arm in ("faulty", "corrected") for variant in variants}
        if checkpoint.is_file():
            saved = json.loads(checkpoint.read_bytes())
            if saved["inputs_sha256"] != settings["inputs_sha256"]:
                raise ValueError(f"Checkpoint inputs differ for {pair.id} and {profile}.")
            runs = saved["runs"]
            if len(runs) != len(expected) or {(run["pair_id"], run["arm"], run["variant"]) for run in runs} != expected:
                raise ValueError(f"Incomplete checkpoint for {pair.id} and {profile}.")
            if static_baseline is not None and [run for run in runs if run["variant"] == "static"] != static_baseline[
                profile, pair.id
            ]:
                raise ValueError(f"Checkpoint static reviews differ from the baseline for {pair.id} and {profile}.")
            errors = {(pair.id, run["arm"], run["variant"]) for run in runs if run["status"] != "success"}
            if retry_errors and errors:
                async with limit:
                    report = await compare_evidence(
                        [pair], inputs.test_evidence, models[profile], concurrency=CONCURRENCY_PER_PAIR,
                        requested_runs=errors,
                    )
                replacements = {(run["arm"], run["variant"]): run for run in report["runs"]}
                previous = [run for run in runs if run["status"] != "success"]
                runs = [replacements.get((run["arm"], run["variant"]), run) for run in runs]
                _write_json(checkpoint, {**saved, "runs": runs, "earlier_errors": saved.get("earlier_errors", []) + previous})
        else:
            runs = [] if static_baseline is None else list(static_baseline[profile, pair.id])
            if static_baseline is None or eligible:
                requested = {(pair.id, arm, "with_test_result") for arm in ("faulty", "corrected")}
                async with limit:
                    report = await compare_evidence(
                        [pair], inputs.test_evidence, models[profile], concurrency=CONCURRENCY_PER_PAIR,
                        requested_runs=requested if static_baseline is not None else None,
                    )
                runs.extend(report["runs"])
            _write_json(checkpoint, {"inputs_sha256": settings["inputs_sha256"], "runs": runs})
        if len(runs) != len(expected) or {(run["pair_id"], run["arm"], run["variant"]) for run in runs} != expected:
            raise ValueError(f"Incomplete checkpoint for {pair.id} and {profile}.")
        counts[profile] += 1
        if counts[profile] % 10 == 0 or counts[profile] == len(inputs.pairs):
            print(f"{profile}: {counts[profile]}/{len(inputs.pairs)} pair results saved.", flush=True)
        return runs

    jobs = [(profile, pair) for pair in inputs.pairs for profile in PROFILES]
    results = await asyncio.gather(*(review_pair(profile, pair) for profile, pair in jobs))
    by_profile = {profile: [] for profile in PROFILES}
    for (profile, _), runs in zip(jobs, results, strict=True):
        by_profile[profile].extend(runs)
    complete = True
    for profile, runs in by_profile.items():
        successful = sum(run["status"] == "success" for run in runs)
        _write_json(output / f"{profile}-{effort}.json", {
            "settings": {**settings, "model": profile}, "runs": runs,
        })
        print(f"{profile}: {successful}/{len(runs)} successful reviews.", flush=True)
        complete &= successful == len(runs)
    return complete


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the fixed held-out comparison across four Codex profiles.")
    parser.add_argument("--wsl-distribution", help="Run Docker in an existing WSL distribution.")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--pair-concurrency", type=int, default=8, help="Maximum simultaneous profile and pair jobs.")
    parser.add_argument("--resume", action="store_true", help="Reuse the frozen inputs and completed checkpoints.")
    parser.add_argument("--retry-errors", action="store_true", help="Repeat failed reviews only when resuming.")
    options = parser.parse_args()
    if options.pair_concurrency < 1:
        parser.error("--pair-concurrency must be at least one")
    if getenv("SANDBOX", "docker") != "docker":
        parser.error("The evidence comparison requires SANDBOX=docker.")
    if options.retry_errors and not options.resume:
        parser.error("--retry-errors requires --resume")
    if options.resume:
        inputs, settings = load_frozen(options.output_dir)
    else:
        if options.output_dir.exists():
            parser.error("Choose a new output directory or use --resume.")
        inputs, settings = prepare_inputs(options.output_dir, options.wsl_distribution)
    eligible = sum(record["eligible"] for record in inputs.test_evidence.values())
    print(f"Frozen {len(inputs.pairs)} holdout pairs, with evidence for {eligible} pairs.", flush=True)
    if not asyncio.run(run_holdout(
        inputs, settings, options.output_dir, options.pair_concurrency, retry_errors=options.retry_errors,
    )):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
