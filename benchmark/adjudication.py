import argparse
import hashlib
import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

from .cases import CasePair
from .scoring import _match_references

type _Variant = Literal["single", "workflow"]
type _Arm = Literal["faulty", "corrected"]
type _Status = Literal["success", "timeout", "invalid_output", "runtime_error"]
type _Verdict = Literal["same_issue", "different_issue", "unclear"]
type _RunKey = tuple[str, _Variant, _Arm]
type _Nonblank = Annotated[str, StringConstraints(pattern=r"\S")]
type _Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

_VARIANTS = ("single", "workflow")
_ARMS = ("faulty", "corrected")
_STATUSES = ("success", "timeout", "invalid_output", "runtime_error")
_PAIR_OUTCOMES = ("correct", "incorrect", "unclear", "incomplete")


class _RunIdentity(BaseModel):
    model_config = ConfigDict(strict=True)

    pair_id: _Nonblank
    variant: _Variant
    arm: _Arm

    @property
    def key(self) -> _RunKey:
        return self.pair_id, self.variant, self.arm


class _Judgment(_RunIdentity):
    model_config = ConfigDict(extra="forbid")

    finding_index: int = Field(ge=1)
    finding_id: _Nonblank
    reference_id: _Nonblank
    verdict: _Verdict
    reason: _Nonblank


class _Judgments(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    source_report_sha256: _Sha256
    method: Literal["manual"]
    judgments: list[_Judgment]


class _SavedFinding(BaseModel):
    model_config = ConfigDict(strict=True)

    id: _Nonblank


class _SavedRun(_RunIdentity):
    source: _Nonblank
    revision: _Nonblank
    task_id: _Nonblank
    status: _Status
    findings: list[_SavedFinding] | None


class _SavedReport(BaseModel):
    model_config = ConfigDict(strict=True)

    settings: dict[str, object]
    coverage: dict[str, int]
    runs: list[_SavedRun]


def _validate_report_runs(report: _SavedReport, pairs: dict[str, CasePair]) -> dict[_RunKey, _SavedRun]:
    runs = {}
    for run in report.runs:
        if run.key in runs:
            raise ValueError(f"Duplicate report run {run.key}")
        pair = pairs.get(run.pair_id)
        if pair is None or (run.source, run.revision, run.task_id) != (pair.source, pair.revision, pair.task_id):
            raise ValueError(f"Report run {run.key} does not match the manifest")
        if (run.status == "success") != (run.findings is not None):
            raise ValueError(f"Report findings do not agree with the status of run {run.key}")
        runs[run.key] = run

    pair_ids = {pair_id for pair_id, _, _ in runs}
    expected = {(pair_id, variant, arm) for pair_id in pair_ids for variant in _VARIANTS for arm in _ARMS}
    if set(runs) != expected:
        raise ValueError("Report must contain one run per variant and arm of every included pair")

    common_arms = {
        (pair_id, arm) for pair_id in pair_ids for arm in _ARMS
        if all(runs[pair_id, variant, arm].status == "success" for variant in _VARIANTS)
    }
    expected_coverage = {
        "total_pairs": len(pair_ids),
        "total_arms": len(pair_ids) * len(_ARMS),
        "common_successful_arms": len(common_arms),
        "common_complete_pairs": sum(all((pair_id, arm) in common_arms for arm in _ARMS) for pair_id in pair_ids),
    }
    if any(report.coverage.get(name) != count for name, count in expected_coverage.items()):
        raise ValueError("Report coverage does not match its stored runs")
    return runs


def _validate_judgments(
    judgments: Sequence[_Judgment],
    runs: dict[_RunKey, _SavedRun],
    references: dict[str, list[str]],
) -> dict[_RunKey, dict[tuple[int, str], _Verdict]]:
    by_run: dict[_RunKey, dict[tuple[int, str], _Verdict]] = {key: {} for key in runs}
    for judgment in judgments:
        run = runs.get(judgment.key)
        if run is None or run.findings is None:
            raise ValueError(f"Judgment must identify a successful report run, got {judgment.key}")
        if judgment.finding_index > len(run.findings) or (
            run.findings[judgment.finding_index - 1].id != judgment.finding_id
        ):
            raise ValueError(f"Judgment finding_index or finding_id does not match run {judgment.key}")
        if judgment.reference_id not in references[judgment.pair_id]:
            raise ValueError(f"Unknown reference_id {judgment.reference_id!r} for pair {judgment.pair_id!r}")

        decision_key = judgment.finding_index, judgment.reference_id
        if decision_key in by_run[judgment.key]:
            raise ValueError(f"Duplicate judgment for run {judgment.key}, finding and reference {decision_key}")
        by_run[judgment.key][decision_key] = judgment.verdict

    for key, run in runs.items():
        expected = len(run.findings or []) * len(references[run.pair_id])
        if len(by_run[key]) != expected:
            raise ValueError(f"Incomplete judgments for run {key}, expected {expected}, got {len(by_run[key])}")
    return by_run


def _target_outcomes(
    references: Sequence[str], decisions: Sequence[dict[str, _Verdict]], arm: _Arm
) -> dict[str, str]:
    # Each target can take its own dummy match. Confirmed edges take priority over possible ones.
    uncertain_cost = len(references) + 1
    costs = []
    for target, reference in enumerate(references):
        candidates = {
            finding: 0 if verdicts[reference] == "same_issue" else uncertain_cost
            for finding, verdicts in enumerate(decisions)
            if verdicts[reference] != "different_issue"
        }
        candidates[len(decisions) + target] = uncertain_cost + 1
        costs.append(candidates)

    assignment = _match_references(costs)
    confirmed, absent = ("matched", "missed") if arm == "faulty" else ("repeated", "not_repeated")
    targets = {}
    for target, reference in enumerate(references):
        finding = assignment[target]
        if finding >= len(decisions):
            targets[reference] = absent
        elif decisions[finding][reference] == "same_issue":
            targets[reference] = confirmed
        else:
            targets[reference] = "unclear"
    return targets


@dataclass(frozen=True)
class _SemanticRun:
    pair_id: str
    variant: _Variant
    arm: _Arm
    status: _Status
    targets: dict[str, str] | None = None
    additional_finding_indices: list[int] | None = None
    unclear_finding_indices: list[int] | None = None


def _rescore_run(
    run: _SavedRun, references: Sequence[str], judgments: dict[tuple[int, str], _Verdict]
) -> _SemanticRun:
    if run.findings is None:
        return _SemanticRun(*run.key, run.status)

    decisions = [
        {reference: judgments[finding, reference] for reference in references}
        for finding in range(1, len(run.findings) + 1)
    ]
    targets = _target_outcomes(references, decisions, run.arm)
    additional, unclear = [], []
    for finding, verdicts in enumerate(decisions, 1):
        evidence = set(verdicts.values())
        if evidence == {"different_issue"}:
            additional.append(finding)
        elif "same_issue" not in evidence and "unclear" in evidence:
            unclear.append(finding)
    return _SemanticRun(*run.key, run.status, targets, additional, unclear)


def _pair_outcome(faulty: _SemanticRun, corrected: _SemanticRun) -> str:
    if faulty.targets is None or corrected.targets is None:
        return "incomplete"
    if "missed" in faulty.targets.values() or "repeated" in corrected.targets.values():
        return "incorrect"
    if "unclear" in faulty.targets.values() or "unclear" in corrected.targets.values():
        return "unclear"
    return "correct"


def _summarize(variant: _Variant, runs: dict[_RunKey, _SemanticRun]) -> dict:
    selected = [run for run in runs.values() if run.variant == variant]
    pair_outcomes = {
        run.pair_id: _pair_outcome(run, runs[run.pair_id, variant, "corrected"])
        for run in selected if run.arm == "faulty"
    }
    statuses = Counter(run.status for run in selected)
    faulty = Counter(
        target for run in selected if run.arm == "faulty" for target in (run.targets or {}).values()
    )
    corrected = Counter(
        target for run in selected if run.arm == "corrected" for target in (run.targets or {}).values()
    )
    totals = Counter(pair_outcomes.values())
    return {
        "target_matches": faulty["matched"],
        "target_misses": faulty["missed"],
        "unclear_targets": faulty["unclear"],
        "repeated_corrected_targets": corrected["repeated"],
        "unclear_corrected_targets": corrected["unclear"],
        "additional_findings": sum(len(run.additional_finding_indices or []) for run in selected),
        "unclear_findings": sum(len(run.unclear_finding_indices or []) for run in selected),
        "status_counts": {status: statuses[status] for status in _STATUSES},
        "pair_outcomes": pair_outcomes,
        **{f"{outcome}_pairs": totals[outcome] for outcome in _PAIR_OUTCOMES},
    }


def rescore_saved_report(
    report_path: str | Path, manifest_path: str | Path, judgments_path: str | Path
) -> dict:
    report_bytes = Path(report_path).read_bytes()
    report_hash = hashlib.sha256(report_bytes).hexdigest()
    decisions = _Judgments.model_validate_json(Path(judgments_path).read_bytes())
    if decisions.source_report_sha256 != report_hash:
        raise ValueError("Judgment source_report_sha256 does not match the report")

    report = _SavedReport.model_validate_json(report_bytes)
    manifest_bytes = Path(manifest_path).read_bytes()
    manifest_hash = hashlib.sha256(manifest_bytes).hexdigest()
    if report.settings.get("manifest_sha256") != manifest_hash:
        raise ValueError("Report manifest_sha256 does not match the manifest")
    manifest = TypeAdapter(list[CasePair]).validate_json(manifest_bytes)
    pairs = {pair.id: pair for pair in manifest}
    if len(pairs) != len(manifest):
        raise ValueError("Duplicate pair ID in manifest")

    runs = _validate_report_runs(report, pairs)
    references = {
        pair.id: [f"{pair.id}:{index}" for index in range(1, len(pair.faulty.expected_findings) + 1)]
        for pair in pairs.values()
    }
    judgments = _validate_judgments(decisions.judgments, runs, references)
    replayed = {key: _rescore_run(run, references[run.pair_id], judgments[key]) for key, run in runs.items()}
    return {
        "source_report_sha256": report_hash,
        "manifest_sha256": manifest_hash,
        "method": decisions.method,
        "settings": report.settings,
        "coverage": report.coverage,
        "runs": [asdict(run) for run in replayed.values()],
        "aggregates": {variant: _summarize(variant, replayed) for variant in _VARIANTS},
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Apply offline semantic judgments to a saved benchmark report.")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--judgments", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args(argv)
    try:
        inputs = (options.report, options.manifest, options.judgments)
        output = options.output.resolve()
        if output in {path.resolve() for path in inputs} or (
            output.exists() and any(path.exists() and output.samefile(path) for path in inputs)
        ):
            parser.error("--output must be separate from the report, manifest and judgments")
        result = rescore_saved_report(options.report, options.manifest, options.judgments)
        output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))

    for variant, summary in result["aggregates"].items():
        print(
            f"{variant} — targets matched {summary['target_matches']}, missed {summary['target_misses']}, "
            f"unclear {summary['unclear_targets']}, repeated {summary['repeated_corrected_targets']}; "
            f"pairs correct {summary['correct_pairs']}, unclear {summary['unclear_pairs']}, "
            f"incomplete {summary['incomplete_pairs']}."
        )


if __name__ == "__main__":
    main()
