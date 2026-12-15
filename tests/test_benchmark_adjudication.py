import asyncio
import hashlib
import json
from pathlib import Path

import pytest

from benchmark.adjudication import _target_outcomes, main, rescore_saved_report
from benchmark.cases import load_case_pairs
from benchmark.comparison import compare_pairs
from code_review.schemas import CodeReview, Finding, FindingList, ReviewedFinding

MANIFEST = Path(__file__).resolve().parents[1] / "benchmark" / "data" / "humanevalfix-python-dev.json"


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.fixture
def saved_review(tmp_path):
    pair = load_case_pairs(MANIFEST)[0]
    ref = pair.faulty.expected_findings[0]
    target = Finding(
        id="F1", file=ref.file, line=ref.line or 1, category="correctness", severity="medium",
        title="The tie rule is inverted around the origin", explanation="The sign-specific operation is reversed.",
    )
    additional = target.model_copy(update={"id": "F2", "title": "Another concern", "explanation": "A naming issue."})
    faulty_source = pair.faulty.request.files[0].content

    async def single(request):
        findings = [additional, target] if request.files[0].content == faulty_source else [additional]
        return FindingList(findings=findings)

    async def workflow(request):
        if request.files[0].content != faulty_source:
            raise TimeoutError("scripted timeout")
        return CodeReview(
            summary="Scripted review",
            recommendation="request_changes",
            findings=[ReviewedFinding(**target.model_dump(), verdict="confirmed", evidence="Script")],
        )

    report = asyncio.run(compare_pairs(
        [pair], single, workflow, model="scripted", reasoning_effort="low", git_commit="commit", max_context_chars=6000
    ))
    report["settings"]["manifest_sha256"] = hashlib.sha256(MANIFEST.read_bytes()).hexdigest()
    report_path = tmp_path / "report.json"
    _write_json(report_path, report)
    judgments = {
        "source_report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
        "method": "manual",
        "judgments": [
            {
                **{key: run[key] for key in ("pair_id", "variant", "arm")},
                "finding_index": index,
                "finding_id": finding["id"],
                "reference_id": f"{pair.id}:1",
                "verdict": "same_issue" if finding["id"] == "F1" else "different_issue",
                "reason": "Comparison with the reference and the stored finding.",
            }
            for run in report["runs"]
            for index, finding in enumerate(run["findings"] or [], 1)
        ],
    }
    judgments_path = tmp_path / "judgments.json"
    _write_json(judgments_path, judgments)
    return report_path, judgments_path, pair.id, judgments


def test_replays_saved_evidence_without_counting_additional_findings_as_false_positives(saved_review):
    report_path, judgments_path, pair_id, _ = saved_review
    original = report_path.read_bytes()

    result = rescore_saved_report(report_path, MANIFEST, judgments_path)

    assert report_path.read_bytes() == original
    assert result["coverage"] == json.loads(original)["coverage"]
    assert result["source_report_sha256"] == hashlib.sha256(original).hexdigest()
    single, workflow = (result["aggregates"][variant] for variant in ("single", "workflow"))
    assert single["target_matches"] == single["correct_pairs"] == 1
    assert single["target_misses"] == single["unclear_targets"] == single["repeated_corrected_targets"] == 0
    assert single["additional_findings"] == 2
    assert "false_positives" not in single
    assert single["pair_outcomes"] == {pair_id: "correct"}
    assert workflow["status_counts"]["timeout"] == 1
    assert workflow["target_misses"] == workflow["correct_pairs"] == 0
    assert workflow["target_matches"] == workflow["incomplete_pairs"] == 1
    assert workflow["pair_outcomes"] == {pair_id: "incomplete"}
    assert result["runs"][-1]["targets"] is None
    assert result["runs"][-1]["additional_finding_indices"] is None
    assert result["runs"][0]["additional_finding_indices"] == [1]


@pytest.mark.parametrize(
    ("faulty", "corrected", "target_state", "pair_outcome"),
    [
        ("same_issue", "same_issue", "matched", "incorrect"),
        ("same_issue", "unclear", "matched", "unclear"),
        ("unclear", "different_issue", "unclear", "unclear"),
        ("different_issue", "unclear", "missed", "incorrect"),
    ],
)
def test_preserves_uncertainty_and_detects_persistence(saved_review, faulty, corrected, target_state, pair_outcome):
    report_path, judgments_path, pair_id, judgments = saved_review
    judgments["judgments"][1]["verdict"] = faulty
    judgments["judgments"][2]["verdict"] = corrected
    _write_json(judgments_path, judgments)

    result = rescore_saved_report(report_path, MANIFEST, judgments_path)

    assert result["runs"][0]["targets"] == {f"{pair_id}:1": target_state}
    single = result["aggregates"]["single"]
    assert single["pair_outcomes"] == {pair_id: pair_outcome}
    assert single["repeated_corrected_targets"] == int(corrected == "same_issue")
    assert single["unclear_corrected_targets"] == int(corrected == "unclear")
    assert single["unclear_findings"] == int(faulty == "unclear") + int(corrected == "unclear")


def test_requires_one_to_one_matches_even_with_uncertain_evidence():
    references = ["sample:1", "sample:2", "sample:3"]
    judgments = [
        {"sample:1": "same_issue", "sample:2": "same_issue", "sample:3": "different_issue"},
        {"sample:1": "unclear", "sample:2": "different_issue", "sample:3": "different_issue"},
    ]

    assert _target_outcomes(references, judgments, "faulty") == {
        "sample:1": "unclear", "sample:2": "matched", "sample:3": "missed",
    }


def test_definite_match_takes_priority_over_two_unclear_matches():
    references = ["sample:1", "sample:2"]
    judgments = [
        {"sample:1": "same_issue", "sample:2": "unclear"},
        {"sample:1": "unclear", "sample:2": "different_issue"},
    ]

    assert _target_outcomes(references, judgments, "faulty") == {
        "sample:1": "matched", "sample:2": "missed",
    }


def test_one_corrected_finding_cannot_repeat_two_targets():
    references = ["sample:1", "sample:2"]
    judgments = [{"sample:1": "same_issue", "sample:2": "same_issue"}]

    outcomes = _target_outcomes(references, judgments, "corrected")

    assert sorted(outcomes.values()) == ["not_repeated", "repeated"]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"finding_id": "wrong"}, "finding_id"),
        ({"finding_id": " F2 "}, "finding_id"),
        ({"finding_index": 3}, "finding_index"),
        ({"finding_index": True}, "valid integer"),
        ({"reference_id": "sample:missing"}, "reference_id"),
        ({"pair_id": "unknown"}, "successful report run"),
        ({"variant": "workflow", "arm": "corrected"}, "successful report run"),
        ({"reason": "  "}, "reason"),
    ],
)
def test_rejects_judgments_that_do_not_match_the_saved_run(saved_review, changes, message):
    report_path, judgments_path, _, judgments = saved_review
    judgments["judgments"][0].update(changes)
    _write_json(judgments_path, judgments)

    with pytest.raises(ValueError, match=message):
        rescore_saved_report(report_path, MANIFEST, judgments_path)


@pytest.mark.parametrize("duplicate", [False, True])
def test_requires_exactly_one_judgment_per_finding_and_target(saved_review, duplicate):
    report_path, judgments_path, _, judgments = saved_review
    if duplicate:
        judgments["judgments"].append(judgments["judgments"][0])
    else:
        judgments["judgments"].pop()
    _write_json(judgments_path, judgments)

    with pytest.raises(ValueError, match="Duplicate judgment" if duplicate else "Incomplete judgments"):
        rescore_saved_report(report_path, MANIFEST, judgments_path)


def test_checks_both_file_hashes(saved_review, tmp_path):
    report_path, judgments_path, _, judgments = saved_review
    other_manifest = tmp_path / "manifest.json"
    other_manifest.write_bytes(MANIFEST.read_bytes() + b"\n")

    with pytest.raises(ValueError, match="manifest_sha256"):
        rescore_saved_report(report_path, other_manifest, judgments_path)

    judgments["source_report_sha256"] = "0" * 64
    _write_json(judgments_path, judgments)
    with pytest.raises(ValueError, match="source_report_sha256"):
        rescore_saved_report(report_path, MANIFEST, judgments_path)


@pytest.mark.parametrize("input_index", range(3))
def test_cli_refuses_to_overwrite_an_input(saved_review, input_index):
    report, judgments, _, _ = saved_review
    inputs = (report, MANIFEST, judgments)
    destination = inputs[input_index]
    original = destination.read_bytes()

    with pytest.raises(SystemExit) as failure:
        main([
            "--report", str(report), "--manifest", str(MANIFEST), "--judgments", str(judgments),
            "--output", str(destination),
        ])

    assert failure.value.code == 2
    assert destination.read_bytes() == original


def test_cli_refuses_to_overwrite_an_input_hardlink(saved_review, tmp_path):
    report, judgments, _, _ = saved_review
    destination = tmp_path / "alias.json"
    destination.hardlink_to(report)
    original = report.read_bytes()

    with pytest.raises(SystemExit) as failure:
        main([
            "--report", str(report), "--manifest", str(MANIFEST), "--judgments", str(judgments),
            "--output", str(destination),
        ])

    assert failure.value.code == 2
    assert report.read_bytes() == original


def test_cli_writes_a_separate_report_and_prints_a_summary(saved_review, tmp_path, capsys):
    report, judgments, pair_id, _ = saved_review
    output = tmp_path / "semantic.json"

    main([
        "--report", str(report), "--manifest", str(MANIFEST), "--judgments", str(judgments),
        "--output", str(output),
    ])

    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["aggregates"]["single"]["pair_outcomes"][pair_id] == "correct"
    assert "targets matched 1" in capsys.readouterr().out
