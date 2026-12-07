"""Repeat the complete frozen held-out comparison at high reasoning."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from .run_cweval_supplement import COMPLETE_DIR
from .run_holdout import (
    OUTPUT_DIR,
    FrozenInputs,
    _frozen_prompt,
    _write_json,
    load_frozen,
    load_holdout_pairs,
    run_holdout,
)

HIGH_DIR = Path("benchmark/results/public-pair-holdout-high")
HIGH_TIMEOUT = 240


def _verified_assessment(path: Path, settings: dict) -> tuple[dict, str]:
    data = (path / "assessment.json").read_bytes()
    assessment = json.loads(data)
    if assessment["inputs_sha256"] != settings["inputs_sha256"]:
        raise ValueError(f"Assessment inputs do not match {path}.")
    for profile in settings["profiles"]:
        raw = (path / f"{profile}-{settings['reasoning_effort']}.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != assessment["report_hashes"][profile]:
            raise ValueError(f"A saved baseline profile report differs for {profile} in {path}.")
    return assessment, hashlib.sha256(data).hexdigest()


def prepare_inputs(base_dir: Path, cweval_dir: Path, output: Path) -> tuple[FrozenInputs, dict]:
    original, settings = load_frozen(base_dir)
    cweval, cweval_settings = load_frozen(cweval_dir)
    baseline, baseline_hash = _verified_assessment(base_dir, settings)
    combined, combined_hash = _verified_assessment(cweval_dir, cweval_settings)
    if settings["reasoning_effort"] != "low" or cweval_settings["reasoning_effort"] != "low":
        raise ValueError("Both input snapshots must come from the low-reasoning comparison.")
    if baseline_hash != combined["baseline_assessment_sha256"]:
        raise ValueError("The completed CWEval supplement uses a different original baseline.")
    if original.pairs != load_holdout_pairs() or cweval.pairs != [pair for pair in original.pairs if pair.source == "CWEval"]:
        raise ValueError("The current holdout pairs differ from the frozen review inputs.")
    if baseline["review_statuses"] != {"success": 528} or combined["review_statuses"] != {"success": 224}:
        raise ValueError("The low-reasoning comparison is incomplete.")

    evidence = {**original.test_evidence, **cweval.test_evidence}
    covered = {pair_id for pair_id, record in evidence.items() if record["eligible"]}
    if len(covered) != 40 or covered != set(combined["holdout_by_dataset"]["Total"]["common_test_pairs"]):
        raise ValueError("The low-reasoning comparison must cover the same 40 evidence pairs.")
    inputs = FrozenInputs(pairs=original.pairs, test_evidence=evidence)
    output.mkdir(parents=True, exist_ok=False)
    snapshot = output / "inputs.json"
    _write_json(snapshot, inputs.model_dump(mode="json"))
    settings = {
        **_frozen_prompt("high"),
        "inputs_sha256": hashlib.sha256(snapshot.read_bytes()).hexdigest(),
        "baseline_assessment_sha256": baseline_hash,
        "complete_low_assessment_sha256": combined_hash,
        "baseline_inputs_sha256": cweval_settings["baseline_inputs_sha256"],
        "docker_image_id": cweval_settings["docker_image_id"],
        "review_timeout_seconds": HIGH_TIMEOUT,
    }
    _write_json(output / "settings.json", settings)
    return inputs, settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--cweval-dir", type=Path, default=COMPLETE_DIR)
    parser.add_argument("--output-dir", type=Path, default=HIGH_DIR)
    parser.add_argument("--pair-concurrency", type=int, default=12, help="Maximum simultaneous profile and pair jobs.")
    parser.add_argument("--resume", action="store_true", help="Continue the frozen run and retry failed reviews only.")
    options = parser.parse_args()
    if options.pair_concurrency < 1:
        parser.error("--pair-concurrency must be at least one")
    if options.resume:
        inputs, settings = load_frozen(options.output_dir)
        if settings["reasoning_effort"] != "high" or settings.get("review_timeout_seconds") != HIGH_TIMEOUT:
            parser.error("The saved run must use the same high-reasoning profile.")
    else:
        if options.output_dir.exists():
            parser.error("Choose a new output directory or use --resume.")
        inputs, settings = prepare_inputs(options.baseline_dir, options.cweval_dir, options.output_dir)
    print(f"Frozen {len(inputs.pairs)} pairs with saved evidence, four models on high reasoning.", flush=True)
    if not asyncio.run(run_holdout(inputs, settings, options.output_dir, options.pair_concurrency, retry_errors=options.resume)):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
