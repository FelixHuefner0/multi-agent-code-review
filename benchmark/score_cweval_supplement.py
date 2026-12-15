"""Score new CWEval reviews while carrying forward the frozen static judgments."""

import argparse
import json
from pathlib import Path

from .run_cweval_supplement import COMPLETE_DIR, SUPPLEMENT_DIR, load_baseline, load_prior_supplement
from .run_holdout import OUTPUT_DIR, _write_json, load_frozen
from .score_holdout import _case_runs, blind_reviews, score


def prepare(baseline: Path, run_dir: Path, prior_supplement: Path | None = None) -> tuple[dict, str, dict, str]:
    original, provenance, static = load_baseline(baseline)
    inputs, settings = load_frozen(run_dir)
    if inputs.pairs != original.pairs or settings["baseline_assessment_sha256"] != provenance["baseline_assessment_sha256"]:
        raise ValueError("The supplement does not use this static baseline.")
    prior_records, prior_runs = {}, {}
    if prior_supplement:
        _, prior_provenance, prior_runs = load_prior_supplement(
            prior_supplement, original, provenance["baseline_assessment_sha256"], static,
        )
        if settings.get("prior_supplement_assessment_sha256") != prior_provenance["prior_supplement_assessment_sha256"]:
            raise ValueError("The supplement does not use this earlier evidence baseline.")
        prior_assessment = json.loads((prior_supplement / "assessment.json").read_bytes())
        prior_records = {
            (run["profile"], run["pair_id"], run["arm"], run["variant"]): run
            for run in prior_assessment["runs"] if run["variant"] == "with_test_result"
        }
    elif settings.get("prior_supplement_assessment_sha256"):
        raise ValueError("Pass --extend-from to carry over the earlier evidence judgments.")

    for profile, run in _case_runs(run_dir, inputs, settings, "CWEval"):
        pair_key = profile, run["pair_id"]
        if run["variant"] == "static" and run not in static[pair_key]:
            raise ValueError(f"A static review changed for {profile} and {run['pair_id']}.")
        if pair_key in prior_runs and run not in prior_runs[pair_key]:
            raise ValueError(f"A reused evidence review changed for {profile} and {run['pair_id']}.")

    assessment = json.loads((baseline / "assessment.json").read_bytes())
    original_records = {
        (run["profile"], run["pair_id"], run["arm"], run["variant"]): run
        for run in assessment["runs"] if run["source"] == "CWEval" and run["variant"] == "static"
    }
    key, blind = blind_reviews(run_dir, inputs, settings, "CWEval")
    carried = {}
    saved_records = original_records | prior_records
    for identifier, record in key.items():
        identity = tuple(record[field] for field in ("profile", "pair_id", "arm", "variant"))
        if identity in saved_records:
            old = saved_records[identity]
            if old["finding_ids"] != record["finding_ids"]:
                raise ValueError(f"Carried judgment no longer matches the findings for {record['pair_id']}.")
            if record["finding_ids"]:
                carried[identifier] = old["decision"]
    additions = "\n".join(line for line in blind.splitlines() if line.split(" ", 1)[0] not in carried) + "\n"
    return settings, blind, carried, additions


def combined_holdout(baseline: dict, cweval: dict) -> dict:
    datasets = {
        "HumanEvalFix": baseline["by_dataset"]["HumanEvalFix"],
        "CWEval": cweval["by_dataset"]["CWEval"],
        "SWR-Bench": baseline["by_dataset"]["SWR-Bench"],
    }
    sources = tuple(datasets.values())
    profiles = datasets["CWEval"]["profiles"]
    if any(source["profiles"].keys() != profiles.keys() for source in sources):
        raise ValueError("All datasets must use the same model profiles.")

    totals = {}
    for profile in profiles:
        scores = [source["profiles"][profile] for source in sources]
        totals[profile] = {
            variant: {metric: sum(row[variant][metric] for row in scores) for metric in scores[0][variant]}
            for variant in ("static_all", "static_on_test_pairs", "with_test_result")
        }
        for field in ("paired_detection_gains", "paired_detection_losses"):
            totals[profile][field] = [pair_id for row in scores for pair_id in row[field]]
    return {
        **datasets,
        "Total": {
            "total_pairs": sum(source["total_pairs"] for source in sources),
            "eligible_pairs": sum(source["eligible_pairs"] for source in sources),
            "common_static_pairs": [pair for source in sources for pair in source["common_static_pairs"]],
            "common_test_pairs": [pair for source in sources for pair in source["common_test_pairs"]],
            "profiles": totals,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--extend-from", type=Path, help="Carry over judgments from the earlier CWEval supplement.")
    parser.add_argument("mode", choices=("prepare", "score"))
    options = parser.parse_args()
    options.run_dir = options.run_dir or (COMPLETE_DIR if options.extend_from else SUPPLEMENT_DIR)
    settings, blind, carried, additions = prepare(options.baseline_dir, options.run_dir, options.extend_from)
    judgments = options.run_dir / "adjudication"
    if options.mode == "prepare":
        judgments.mkdir(exist_ok=True)
        (judgments / "cweval.txt").write_text(blind, encoding="utf-8", newline="\n")
        (judgments / "cweval-new.txt").write_text(additions, encoding="utf-8", newline="\n")
        print(f"Prepared blinded new reviews in {judgments / 'cweval-new.txt'}.")
        return

    if (judgments / "cweval-new.txt").read_text(encoding="utf-8") != additions:
        raise ValueError("The new reviews have changed since preparing judgments.")
    new = json.loads((judgments / "cweval-new-judgments.json").read_bytes())
    if new.keys() & carried.keys():
        raise ValueError("New judgments must not replace carried judgments.")
    _write_json(judgments / "cweval-judgments.json", {**carried, **new})
    frozen, _ = load_frozen(options.run_dir)
    evaluation = score(options.run_dir, frozen, settings, judgments)
    evaluation["method"] = "Carried judgments and semantic matching of new reviews with profile and arm labels hidden"
    evaluation["baseline_assessment_sha256"] = settings["baseline_assessment_sha256"]
    if options.extend_from:
        evaluation["prior_supplement_assessment_sha256"] = settings["prior_supplement_assessment_sha256"]
    baseline_assessment = json.loads((options.baseline_dir / "assessment.json").read_bytes())
    evaluation["holdout_by_dataset"] = combined_holdout(baseline_assessment, evaluation)
    _write_json(options.run_dir / "assessment.json", evaluation)


if __name__ == "__main__":
    main()
