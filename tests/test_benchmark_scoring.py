from pathlib import Path

import pytest

from benchmark.cases import ReferenceFinding, load_case_pairs
from benchmark.scoring import (
    FindingScore,
    clean_false_positive_rate,
    combine_scores,
    score_findings,
    score_pair,
)
from code_review.schemas import Category, Finding

DEVELOPMENT_PAIRS = Path(__file__).resolve().parents[1] / "benchmark" / "data" / "humanevalfix-python-dev.json"


def finding(
    file: str, title: str, *, line: int = 1, explanation: str = "", category: Category = "correctness"
) -> Finding:
    return Finding(
        id="F1", file=file, line=line, category=category, severity="medium", title=title, explanation=explanation
    )


def test_aggregates_scripted_reviews_for_all_three_humanevalfix_pairs():
    rounding_pair, collatz_pair, average_pair = load_case_pairs(DEVELOPMENT_PAIRS)
    rounding = score_pair(
        rounding_pair,
        [
            finding("closest_integer.py", "It `ROUNDS`   toward zero", line=14),
            finding("closest_integer.py", "Uses floor for positive values", line=20),
        ],
        [],
    )
    collatz = score_pair(collatz_pair, [], [])
    average = score_pair(
        average_pair,
        [finding("rounded_avg.py", "The divisor omits the +1", line=9)],
        [finding("rounded_avg.py", "The divisor omits the +1", line=7)],
    )

    assert rounding.faulty == FindingScore(true_positives=1, false_positives=1, localized=1, localizable=1)
    assert rounding.correct
    assert collatz.faulty == FindingScore(false_negatives=1)
    assert not collatz.correct
    assert average.faulty == FindingScore(true_positives=1, localizable=1)
    assert average.corrected == FindingScore(false_positives=1)
    assert not average.correct

    total = combine_scores(
        [rounding.faulty, rounding.corrected, collatz.faulty, collatz.corrected, average.faulty, average.corrected]
    )
    assert total == FindingScore(
        true_positives=2, false_positives=2, false_negatives=1, localized=1, localizable=2
    )
    assert total.precision == 0.5
    assert total.recall == pytest.approx(2 / 3)
    assert total.f1 == pytest.approx(4 / 7)
    assert total.localization_accuracy == 0.5


def test_maximizes_matches_when_references_overlap():
    references = [
        ReferenceFinding(
            file="calc.py", category="correctness", description="Wide", line=3, match_terms=["fault", "rounding"]
        ),
        ReferenceFinding(
            file="calc.py", category="correctness", description="Narrow", line=4, match_terms=["fault"]
        ),
    ]
    predictions = [finding("calc.py", "fault", line=3), finding("calc.py", "rounding", line=3)]

    assert score_findings(references, predictions) == FindingScore(
        true_positives=2, localized=1, localizable=2
    )


def test_prefers_localization_across_equally_complete_assignments():
    references = [
        ReferenceFinding(file="calc.py", category="correctness", description="fault", line=3),
        ReferenceFinding(file="calc.py", category="correctness", description="fault", line=4),
    ]
    predictions = [finding("calc.py", "fault", line=4), finding("calc.py", "fault", line=3)]

    assert score_findings(references, predictions) == FindingScore(
        true_positives=2, localized=2, localizable=2
    )


@pytest.mark.parametrize("known_line_first", [False, True])
def test_prefers_known_line_when_neither_reference_is_localized(known_line_first):
    references = [
        ReferenceFinding(file="calc.py", category="correctness", description="fault", line=3),
        ReferenceFinding(file="calc.py", category="correctness", description="fault"),
    ]
    if not known_line_first:
        references.reverse()
    prediction = finding("calc.py", "fault", line=2)

    assert score_findings(references, [prediction]) == FindingScore(
        true_positives=1, false_negatives=1, localizable=1
    )


def test_deduplicates_predictions_even_when_references_overlap():
    references = [
        ReferenceFinding(file="calc.py", category="correctness", description="fault", line=3),
        ReferenceFinding(file="calc.py", category="correctness", description="fault", line=4),
    ]
    prediction = finding("calc.py", "fault", line=3)
    duplicate = prediction.model_copy(update={"id": "F2", "file": r".\calc.py", "title": "  FAULT  "})

    assert score_findings(references, [prediction, duplicate]) == FindingScore(
        true_positives=1, false_positives=1, false_negatives=1, localized=1, localizable=1
    )


def test_normalizes_path_and_matches_full_description_in_explanation():
    reference = ReferenceFinding(file="src/./calc.py", category="correctness", description="rounds toward zero")
    prediction = finding(
        r"src\archive\..\calc.py",
        "Rounding issue",
        explanation="This `ROUNDS`\t Toward\nZero on ties.",
    )

    score = score_findings([reference], [prediction])

    assert score == FindingScore(true_positives=1)
    assert score.localization_accuracy is None


@pytest.mark.parametrize(
    "prediction",
    [
        finding("SRC/calc.py", "rounds toward zero"),
        finding("src/calc.py", "rounds toward zero", category="design"),
        finding("src/calc.py", "rounds to the nearest integer"),
        finding("src/calc.py", "rounds toward zeroed values"),
        finding("src/calc.py", "rounds toward", explanation="zero on ties"),
    ],
)
def test_requires_matching_path_category_and_whole_cause(prediction):
    reference = ReferenceFinding(file="src/calc.py", category="correctness", description="rounds toward zero")

    assert score_findings([reference], [prediction]) == FindingScore(false_positives=1, false_negatives=1)


def test_reports_corrected_findings_against_corrected_references():
    pair = load_case_pairs(DEVELOPMENT_PAIRS)[0]
    other_reference = ReferenceFinding(
        file="closest_integer.py", category="correctness", description="overflows the upper bound"
    )
    pair = pair.model_copy(update={
        "corrected": pair.corrected.model_copy(update={"expected_findings": [other_reference]})
    })
    result = score_pair(
        pair,
        [finding("closest_integer.py", "rounds toward zero", line=12)],
        [finding("closest_integer.py", "overflows the upper bound", line=10)],
    )

    assert result.correct
    assert result.corrected == FindingScore(true_positives=1)


def test_handles_empty_counts_and_counts_only_verified_clean_cases():
    reference = ReferenceFinding(file="calc.py", category="correctness", description="rounds toward zero")
    empty = score_findings([], [])
    missed = score_findings([reference], [])
    false_alarms = score_findings([], [finding("calc.py", "Different fault"), finding("calc.py", "Another fault")])

    assert combine_scores([]) == empty
    assert empty.precision is empty.recall is empty.f1 is empty.localization_accuracy is None
    assert missed.precision is None
    assert missed.recall == missed.f1 == 0
    assert false_alarms.precision == false_alarms.f1 == 0
    assert false_alarms.recall is None
    assert clean_false_positive_rate([]) is None
    assert clean_false_positive_rate([empty, false_alarms]) == 0.5
    with pytest.raises(ValueError, match="verified clean"):
        clean_false_positive_rate([missed])
