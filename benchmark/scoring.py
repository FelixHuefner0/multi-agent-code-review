import re
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from posixpath import normpath

from code_review.schemas import Finding

from .cases import CasePair, ReferenceFinding


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


@dataclass(frozen=True)
class FindingScore:
    true_positives: int = 0
    false_positives: int = 0
    false_negatives: int = 0
    localized: int = 0
    localizable: int = 0

    @property
    def precision(self) -> float | None:
        return _ratio(self.true_positives, self.true_positives + self.false_positives)

    @property
    def recall(self) -> float | None:
        return _ratio(self.true_positives, self.true_positives + self.false_negatives)

    @property
    def f1(self) -> float | None:
        hits = 2 * self.true_positives
        return _ratio(hits, hits + self.false_positives + self.false_negatives)

    @property
    def localization_accuracy(self) -> float | None:
        return _ratio(self.localized, self.localizable)


@dataclass(frozen=True)
class PairScore:
    faulty: FindingScore
    corrected: FindingScore
    correct: bool


def _normalize_path(path: str) -> str:
    return normpath(path.replace("\\", "/"))


def _normalize_text(text: str) -> str:
    return " ".join(text.replace("`", "").casefold().split())


def _match_references(costs: Sequence[dict[int, int]]) -> dict[int, int]:
    # Each cheapest augmenting path adds one match while preserving the minimum total cost.
    prediction_offset = len(costs)
    matched_references: dict[int, int] = {}
    matched_predictions: dict[int, int] = {}
    while True:
        distance = {ref: 0 for ref in range(prediction_offset) if ref not in matched_references}
        previous: dict[int, int] = {}
        pending = deque(distance)
        while pending:
            node = pending.popleft()
            edges: Iterable[tuple[int, int]]
            if node < prediction_offset:
                edges = (
                    (prediction_offset + pred, cost)
                    for pred, cost in costs[node].items()
                    if matched_references.get(node) != pred
                )
            else:
                pred = node - prediction_offset
                ref = matched_predictions.get(pred)
                if ref is None:
                    continue
                edges = ((ref, -costs[ref][pred]),)

            for neighbor, cost in edges:
                candidate = distance[node] + cost
                if neighbor not in distance or candidate < distance[neighbor]:
                    distance[neighbor] = candidate
                    previous[neighbor] = node
                    pending.append(neighbor)

        end = min(
            (
                node
                for node in distance
                if node >= prediction_offset and node - prediction_offset not in matched_predictions
            ),
            key=distance.__getitem__,
            default=None,
        )
        if end is None:
            return matched_references

        while end is not None:
            ref = previous[end]
            pred = end - prediction_offset
            old_prediction = matched_references.get(ref)
            if old_prediction is not None:
                del matched_predictions[old_prediction]
            matched_references[ref] = pred
            matched_predictions[pred] = ref
            end = previous.get(ref)


def score_findings(expected_findings: Sequence[ReferenceFinding], findings: Sequence[Finding]) -> FindingScore:
    observations = dict.fromkeys(
        (
            _normalize_path(finding.file),
            finding.category,
            finding.line,
            _normalize_text(finding.title),
            _normalize_text(finding.explanation),
        )
        for finding in findings
    )
    # One line hit outweighs any gains in the number of matched references with a known line.
    line_miss_cost = len(expected_findings) + 1
    costs = []
    for expected in expected_findings:
        path = _normalize_path(expected.file)
        phrases = [_normalize_text(term) for term in (expected.match_terms or [expected.description])]
        patterns = [re.compile(rf"(?<!\w){re.escape(phrase)}(?!\w)") for phrase in phrases if phrase]
        start_line = expected.line
        end_line = expected.end_line or start_line
        unlocalized_cost = line_miss_cost if start_line is not None else line_miss_cost + 1
        candidates = {}
        for index, (finding_path, category, line, title, explanation) in enumerate(observations):
            if finding_path != path or category != expected.category:
                continue
            if any(pattern.search(title) or pattern.search(explanation) for pattern in patterns):
                localized = start_line is not None and end_line is not None and start_line <= line <= end_line
                candidates[index] = 0 if localized else unlocalized_cost
        costs.append(candidates)

    matches = _match_references(costs)
    hits = len(matches)
    return FindingScore(
        true_positives=hits,
        false_positives=len(findings) - hits,
        false_negatives=len(expected_findings) - hits,
        localized=sum(costs[ref][pred] == 0 for ref, pred in matches.items()),
        localizable=sum(expected_findings[ref].line is not None for ref in matches),
    )


def score_pair(pair: CasePair, faulty_findings: Sequence[Finding], corrected_findings: Sequence[Finding]) -> PairScore:
    faulty = score_findings(pair.faulty.expected_findings, faulty_findings)
    corrected = score_findings(pair.corrected.expected_findings, corrected_findings)
    recurring_targets = score_findings(pair.faulty.expected_findings, corrected_findings).true_positives
    return PairScore(faulty=faulty, corrected=corrected, correct=faulty.false_negatives == 0 and recurring_targets == 0)


def combine_scores(scores: Iterable[FindingScore]) -> FindingScore:
    scores = tuple(scores)
    return FindingScore(
        true_positives=sum(score.true_positives for score in scores),
        false_positives=sum(score.false_positives for score in scores),
        false_negatives=sum(score.false_negatives for score in scores),
        localized=sum(score.localized for score in scores),
        localizable=sum(score.localizable for score in scores),
    )


def clean_false_positive_rate(scores_from_verified_clean_cases: Sequence[FindingScore]) -> float | None:
    if any(score.true_positives or score.false_negatives for score in scores_from_verified_clean_cases):
        raise ValueError("The false-positive rate requires verified clean cases with no reference findings")
    cases_with_false_alarms = sum(score.false_positives > 0 for score in scores_from_verified_clean_cases)
    return _ratio(cases_with_false_alarms, len(scores_from_verified_clean_cases))
