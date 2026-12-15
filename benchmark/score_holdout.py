"""Prepare blind semantic judgments and aggregate them against the frozen holdout."""

import argparse
import hashlib
import json
import random
from collections import Counter
from pathlib import Path

from .run_holdout import OUTPUT_DIR, FrozenInputs, _write_json, load_frozen

SOURCES = {"HumanEvalFix": "humanevalfix", "CWEval": "cweval", "SWR-Bench": "swrbench"}
ARMS = ("faulty", "corrected")


def _case_runs(root: Path, inputs: FrozenInputs, settings: dict, source: str) -> list[tuple[str, dict]]:
    cases = []
    for pair in inputs.pairs:
        if pair.source != source:
            continue
        variants = ("static", "with_test_result") if inputs.test_evidence[pair.id]["eligible"] else ("static",)
        expected = {(pair.id, arm, variant) for arm in ARMS for variant in variants}
        for profile in settings["profiles"]:
            checkpoint = root / "checkpoints" / f"{profile}--{pair.id}.json"
            saved = json.loads(checkpoint.read_bytes())
            if saved["inputs_sha256"] != settings["inputs_sha256"]:
                raise ValueError(f"Input snapshot differs for {profile} and {pair.id}.")
            runs = saved["runs"]
            if len(runs) != len(expected) or {(run["pair_id"], run["arm"], run["variant"]) for run in runs} != expected:
                raise ValueError(f"Unexpected review coverage for {profile} and {pair.id}.")
            cases.extend((profile, run) for run in runs)
    return cases


def blind_reviews(root: Path, inputs: FrozenInputs, settings: dict, source: str) -> tuple[dict, str]:
    cases = _case_runs(root, inputs, settings, source)
    slug = SOURCES[source]
    randomizer = random.Random(73803)
    key, lines = {}, []
    for pair in inputs.pairs:
        if pair.source != source:
            continue
        reference, = pair.faulty.expected_findings
        lines.append(f"TARGET {pair.id} | {reference.description}")
        records = [(profile, run) for profile, run in cases if run["pair_id"] == pair.id]
        randomizer.shuffle(records)
        for profile, run in records:
            identifier = f"{slug[0].upper()}{len(key) + 1:03d}"
            findings = [
                {name: finding[name] for name in ("id", "line", "title", "explanation")}
                for finding in (run["findings"] or [])
            ]
            key[identifier] = {
                "profile": profile,
                **{name: run[name] for name in ("source", "pair_id", "arm", "variant", "status")},
                "finding_ids": [finding["id"] for finding in findings],
            }
            if findings:
                lines.append(f"{identifier} {json.dumps(findings, ensure_ascii=False)}")
    return key, "\n".join(lines) + "\n"


def score(root: Path, inputs: FrozenInputs, settings: dict, judgments_dir: Path) -> dict:
    records = []
    outcomes = {}
    active_sources = {source: slug for source, slug in SOURCES.items() if any(pair.source == source for pair in inputs.pairs)}
    for source, slug in active_sources.items():
        key, blind = blind_reviews(root, inputs, settings, source)
        if (judgments_dir / f"{slug}.txt").read_text(encoding="utf-8") != blind:
            raise ValueError(f"The blinded review contents have changed since scoring for {source}.")
        decisions = json.loads((judgments_dir / f"{slug}-judgments.json").read_bytes())
        expected = {identifier for identifier, record in key.items() if record["finding_ids"]}
        if decisions.keys() != expected:
            raise ValueError(f"Judgments for {source} must cover every review with findings exactly once.")
        for identifier, record in key.items():
            decision = decisions.get(identifier)
            if decision not in (None, "?") and decision not in record["finding_ids"]:
                raise ValueError(f"Unknown finding ID for {identifier}: {decision!r}")
            if record["status"] != "success":
                outcome = "unavailable"
            elif decision == "?":
                outcome = "unclear"
            else:
                outcome = "same_issue" if decision else "target_absent"
            outcomes[record["profile"], record["pair_id"], record["variant"], record["arm"]] = outcome
            records.append({"blind_id": identifier, **record, "outcome": outcome, "decision": decision})

    def complete(profile, pair_id, variant):
        return all(outcomes.get((profile, pair_id, variant, arm), "unavailable") != "unavailable" for arm in ARMS)

    def summarize(profile, pairs, variant):
        faulty = Counter(outcomes[profile, pair_id, variant, "faulty"] for pair_id in pairs)
        corrected = Counter(outcomes[profile, pair_id, variant, "corrected"] for pair_id in pairs)
        return {
            "pairs": len(pairs), "detected": faulty["same_issue"], "missed": faulty["target_absent"],
            "repeated_after_fix": corrected["same_issue"], "unclear_faulty": faulty["unclear"],
            "unclear_corrected": corrected["unclear"],
        }

    profiles = settings["profiles"]
    report_hashes = {}
    case_runs = [case for source in active_sources for case in _case_runs(root, inputs, settings, source)]
    for profile in profiles:
        raw = (root / f"{profile}-{settings['reasoning_effort']}.json").read_bytes()
        report = json.loads(raw)
        if report["settings"] != {**settings, "model": profile} or report["runs"] != [
            run for model, run in case_runs if model == profile
        ]:
            raise ValueError(f"Saved profile report differs from the scored checkpoints for {profile}.")
        report_hashes[profile] = hashlib.sha256(raw).hexdigest()

    comparison = {}
    for source in (*active_sources, "Total"):
        planned = [pair.id for pair in inputs.pairs if source in (pair.source, "Total")]
        eligible = [pair_id for pair_id in planned if inputs.test_evidence[pair_id]["eligible"]]
        static = [pair_id for pair_id in planned if all(complete(profile, pair_id, "static") for profile in profiles)]
        tested = [
            pair_id for pair_id in eligible if pair_id in static
            and all(complete(profile, pair_id, "with_test_result") for profile in profiles)
        ]
        comparison[source] = {
            "total_pairs": len(planned), "eligible_pairs": len(eligible),
            "common_static_pairs": static, "common_test_pairs": tested,
            "profiles": {
                profile: {
                    "static_all": summarize(profile, static, "static"),
                    "static_on_test_pairs": summarize(profile, tested, "static"),
                    "with_test_result": summarize(profile, tested, "with_test_result"),
                    "paired_detection_gains": [pair for pair in tested if (
                        outcomes[profile, pair, "static", "faulty"],
                        outcomes[profile, pair, "with_test_result", "faulty"],
                    ) == ("target_absent", "same_issue")],
                    "paired_detection_losses": [pair for pair in tested if (
                        outcomes[profile, pair, "static", "faulty"],
                        outcomes[profile, pair, "with_test_result", "faulty"],
                    ) == ("same_issue", "target_absent")],
                }
                for profile in profiles
            },
        }
    return {
        "method": "Semantic matching with model, review condition and code version labels hidden",
        "inputs_sha256": settings["inputs_sha256"],
        "report_hashes": report_hashes,
        "review_statuses": dict(Counter(record["status"] for record in records)),
        "by_dataset": comparison, "runs": records,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=OUTPUT_DIR)
    commands = parser.add_subparsers(dest="mode", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("--source", choices=SOURCES)
    commands.add_parser("score")
    options = parser.parse_args()
    inputs, settings = load_frozen(options.run_dir)
    judgments = options.run_dir / "adjudication"
    if options.mode == "score":
        evaluation = score(options.run_dir, inputs, settings, judgments)
        _write_json(options.run_dir / "assessment.json", evaluation)
        return

    judgments.mkdir(exist_ok=True)
    for source in (options.source,) if options.source else SOURCES:
        if not any(pair.source == source for pair in inputs.pairs):
            continue
        _, blind = blind_reviews(options.run_dir, inputs, settings, source)
        target = judgments / f"{SOURCES[source]}.txt"
        if target.is_file() and target.read_text(encoding="utf-8") != blind:
            raise ValueError(f"Existing blinded review differs for {source}.")
        target.write_text(blind, encoding="utf-8", newline="\n")
        print(f"Prepared {target}.")


if __name__ == "__main__":
    main()
