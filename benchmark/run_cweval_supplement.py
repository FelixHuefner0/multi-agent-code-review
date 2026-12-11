"""Add vetted CWEval test evidence to the frozen held-out comparison."""

import argparse
import asyncio
import hashlib
import json
import subprocess
from collections import defaultdict
from functools import partial
from os import getenv
from pathlib import Path

from code_review.tools.sandbox import DOCKER_IMAGE, run_python

from .cweval_holdout_checks_first import CHECKS as FIRST_CHECKS
from .cweval_holdout_checks_last import CHECKS as LAST_CHECKS
from .cweval_holdout_guard_checks import CHECKS as GUARD_CHECKS
from .run_comparison import _run_wsl_sandbox, _wsl_prefix
from .run_development_comparison import collect_evidence
from .run_holdout import OUTPUT_DIR, FrozenInputs, _write_json, load_frozen, run_holdout

SUPPLEMENT_DIR = Path("benchmark/results/public-pair-holdout-cweval-supplement")
COMPLETE_DIR = Path("benchmark/results/public-pair-holdout-cweval-complete")


def load_baseline(path: Path) -> tuple[FrozenInputs, dict, dict[tuple[str, str], list[dict]]]:
    original, settings = load_frozen(path)
    if settings["reasoning_effort"] != "low":
        raise ValueError("The staged CWEval supplement requires the original low-reasoning run.")
    pairs = [pair for pair in original.pairs if pair.source == "CWEval"]
    if len(pairs) != 14:
        raise ValueError("The supplement requires the original 14 CWEval holdout pairs.")
    pair_ids = {pair.id for pair in pairs}
    assessment_data = (path / "assessment.json").read_bytes()
    assessment = json.loads(assessment_data)
    if assessment["inputs_sha256"] != settings["inputs_sha256"]:
        raise ValueError("Baseline assessment does not match the frozen input snapshot.")

    static = defaultdict(list)
    for profile in settings["profiles"]:
        report_data = (path / f"{profile}-{settings['reasoning_effort']}.json").read_bytes()
        if hashlib.sha256(report_data).hexdigest() != assessment["report_hashes"][profile]:
            raise ValueError(f"Baseline report has changed for {profile}.")
        report = json.loads(report_data)
        if report["settings"] != {**settings, "model": profile}:
            raise ValueError(f"Baseline review settings differ for {profile}.")
        for run in report["runs"]:
            if run["pair_id"] in pair_ids and run["variant"] == "static":
                static[profile, run["pair_id"]].append(run)
        for pair in pairs:
            runs = static[profile, pair.id]
            if len(runs) != 2 or {run["arm"] for run in runs if run["status"] == "success"} != {"faulty", "corrected"}:
                raise ValueError(f"Expected two successful static reviews for {profile} and {pair.id}.")

    inputs = FrozenInputs(pairs=pairs, test_evidence={pair.id: original.test_evidence[pair.id] for pair in pairs})
    provenance = {
        **settings,
        "baseline_inputs_sha256": settings["inputs_sha256"],
        "baseline_assessment_sha256": hashlib.sha256(assessment_data).hexdigest(),
        "baseline_report_hashes": assessment["report_hashes"],
    }
    return inputs, provenance, dict(static)


def load_prior_supplement(
    path: Path, inputs: FrozenInputs, baseline_hash: str, static: dict[tuple[str, str], list[dict]]
) -> tuple[FrozenInputs, dict, dict[tuple[str, str], list[dict]]]:
    prior, settings = load_frozen(path)
    eligible = {pair_id for pair_id, record in prior.test_evidence.items() if record["eligible"]}
    if prior.pairs != inputs.pairs or settings["baseline_assessment_sha256"] != baseline_hash:
        raise ValueError("The earlier supplement does not use this static baseline.")
    if eligible != (FIRST_CHECKS | LAST_CHECKS).keys() or eligible & GUARD_CHECKS.keys():
        raise ValueError("The earlier supplement must cover exactly the original nine evidence pairs.")
    assessment_data = (path / "assessment.json").read_bytes()
    assessment = json.loads(assessment_data)
    if assessment["inputs_sha256"] != settings["inputs_sha256"]:
        raise ValueError("The earlier supplement assessment does not match its inputs.")

    carried = {}
    for profile in settings["profiles"]:
        raw = (path / f"{profile}-{settings['reasoning_effort']}.json").read_bytes()
        report = json.loads(raw)
        if hashlib.sha256(raw).hexdigest() != assessment["report_hashes"][profile] or report["settings"] != {
            **settings, "model": profile,
        }:
            raise ValueError(f"The earlier supplement report differs for {profile}.")
        for pair in prior.pairs:
            runs = [run for run in report["runs"] if run["pair_id"] == pair.id]
            static_runs = [run for run in runs if run["variant"] == "static"]
            test_runs = [run for run in runs if run["variant"] == "with_test_result"]
            if static_runs != static[profile, pair.id]:
                raise ValueError(f"A static baseline review differs in the earlier supplement for {profile}, {pair.id}.")
            if pair.id in eligible:
                if len(test_runs) != 2 or {run["arm"] for run in test_runs if run["status"] == "success"} != {
                    "faulty", "corrected",
                }:
                    raise ValueError(f"An evidence review is missing from the earlier supplement for {profile}, {pair.id}.")
                carried[profile, pair.id] = runs
            elif test_runs:
                raise ValueError(f"Unexpected evidence reviews in the earlier supplement for {profile}, {pair.id}.")

    provenance = {
        "prior_supplement_inputs_sha256": settings["inputs_sha256"],
        "prior_supplement_assessment_sha256": hashlib.sha256(assessment_data).hexdigest(),
        "prior_supplement_report_hashes": assessment["report_hashes"],
    }
    return prior, provenance, carried


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--extend-from", type=Path, help="Reuse the nine tested pairs from a saved CWEval supplement.")
    parser.add_argument("--wsl-distribution", help="Run Docker in an existing WSL distribution.")
    parser.add_argument("--resume", action="store_true", help="Reuse the frozen evidence and completed checkpoints.")
    options = parser.parse_args()
    options.output_dir = options.output_dir or (COMPLETE_DIR if options.extend_from else SUPPLEMENT_DIR)
    if getenv("SANDBOX", "docker") != "docker":
        parser.error("The evidence comparison requires SANDBOX=docker.")
    if not options.resume and options.output_dir.exists():
        parser.error("Choose a new output directory or use --resume.")

    inputs, settings, static = load_baseline(options.baseline_dir)
    prior, prior_settings, carried = None, {}, {}
    if options.extend_from:
        prior, prior_settings, carried = load_prior_supplement(
            options.extend_from, inputs, settings["baseline_assessment_sha256"], static,
        )
    if options.resume:
        frozen, previous = load_frozen(options.output_dir)
        if frozen.pairs != inputs.pairs or previous["baseline_assessment_sha256"] != settings["baseline_assessment_sha256"]:
            raise ValueError("The supplement does not use this static baseline.")
        if previous.get("prior_supplement_assessment_sha256") != prior_settings.get("prior_supplement_assessment_sha256"):
            raise ValueError("The supplement does not use this earlier evidence baseline.")
        inputs, settings = frozen, previous
    else:
        docker_prefix = _wsl_prefix(options.wsl_distribution) if options.wsl_distribution else []
        image_id = subprocess.check_output(
            [*docker_prefix, "docker", "image", "inspect", DOCKER_IMAGE, "--format", "{{.Id}}"],
            text=True, timeout=15,
        ).strip()
        execute = (
            partial(_run_wsl_sandbox, distribution=options.wsl_distribution) if options.wsl_distribution else run_python
        )
        checks = GUARD_CHECKS if prior else FIRST_CHECKS | LAST_CHECKS
        evidence = collect_evidence(inputs.pairs, execute, checks=checks)
        if prior:
            if any(not evidence[pair_id]["eligible"] for pair_id in GUARD_CHECKS):
                raise ValueError("At least one of the five guard checks failed to produce reproducible evidence.")
            evidence = {**prior.test_evidence, **{pair_id: evidence[pair_id] for pair_id in GUARD_CHECKS}}
        inputs = FrozenInputs(pairs=inputs.pairs, test_evidence=evidence)
        options.output_dir.mkdir(parents=True, exist_ok=False)
        input_path = options.output_dir / "inputs.json"
        _write_json(input_path, inputs.model_dump(mode="json"))
        settings.update({
            **prior_settings,
            "inputs_sha256": hashlib.sha256(input_path.read_bytes()).hexdigest(),
            "docker_image": DOCKER_IMAGE,
            "docker_image_id": image_id,
        })
        _write_json(options.output_dir / "settings.json", settings)

    if carried:
        checkpoints = options.output_dir / "checkpoints"
        checkpoints.mkdir(exist_ok=True)
        for (profile, pair_id), runs in carried.items():
            checkpoint = checkpoints / f"{profile}--{pair_id}.json"
            saved = {"inputs_sha256": settings["inputs_sha256"], "runs": runs}
            if checkpoint.exists():
                if json.loads(checkpoint.read_bytes()) != saved:
                    raise ValueError(f"A reused checkpoint differs for {profile}, {pair_id}.")
            else:
                _write_json(checkpoint, saved)

    eligible = sum(record["eligible"] for record in inputs.test_evidence.values())
    reused = sum(record["eligible"] for record in prior.test_evidence.values()) if prior else 0
    print(
        f"CWEval pairs with verified evidence: {eligible}/{len(inputs.pairs)}. New reviews per model: {2 * (eligible - reused)}.",
        flush=True,
    )
    if not asyncio.run(run_holdout(
        inputs, settings, options.output_dir, pair_concurrency=8, retry_errors=options.resume, static_baseline=static,
    )):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
