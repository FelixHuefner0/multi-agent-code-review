import asyncio
import json
from pathlib import Path

import pytest

from benchmark.cases import load_case_pairs
from benchmark.comparison import InvalidReviewOutput, compare_pairs
from code_review.schemas import CodeReview, Finding, FindingList, ReviewedFinding

DEVELOPMENT_PAIRS = Path(__file__).resolve().parents[1] / "benchmark" / "data" / "humanevalfix-python-dev.json"
SETTINGS = {"model": "scripted", "reasoning_effort": "low", "git_commit": "6117b20", "max_context_chars": 6000}


def scripted_findings(pairs):
    return {
        version.request.files[0].content: [
            Finding(
                id=f"F{index}", file=reference.file, line=reference.line or 1,
                category=reference.category, severity="medium", title="Scripted finding",
                explanation=reference.description,
            )
            for index, reference in enumerate(version.expected_findings, 1)
        ]
        for pair in pairs
        for version in (pair.faulty, pair.corrected)
    }


def scripted_workflow(findings):
    return CodeReview(
        summary="Scripted review",
        recommendation="request_changes" if findings else "approve",
        findings=[
            ReviewedFinding(**finding.model_dump(), verdict="confirmed", evidence="Verbatim evidence")
            for finding in findings
        ],
    )


@pytest.mark.asyncio
async def test_compares_real_pairs_with_fresh_requests_and_bounded_concurrency():
    pairs = load_case_pairs(DEVELOPMENT_PAIRS)
    expected = scripted_findings(pairs)
    requests = {"single": [], "workflow": []}
    active = peak = 0

    async def review(request, variant):
        nonlocal active, peak
        requests[variant].append(request)
        active += 1
        peak = max(active, peak)
        try:
            await asyncio.sleep(0)
            findings = expected[request.files[0].content]
            request.files[0].content = "# mutated callback copy"
            return FindingList(findings=findings) if variant == "single" else scripted_workflow(findings)
        finally:
            active -= 1

    report = await compare_pairs(
        pairs, lambda request: review(request, "single"), lambda request: review(request, "workflow"), **SETTINGS
    )

    assert peak == 2
    assert len(requests["single"]) == len(requests["workflow"]) == 2 * len(pairs)
    assert len({id(request) for group in requests.values() for request in group}) == 4 * len(pairs)
    assert all(
        version.request.files[0].content in expected
        for pair in pairs
        for version in (pair.faulty, pair.corrected)
    )
    assert report["settings"] == {**SETTINGS, "concurrency": 2}
    assert [
        (run["pair_id"], run["variant"], run["arm"]) for run in report["runs"]
    ] == [
        (pair.id, variant, arm) for pair in pairs for variant in ("single", "workflow") for arm in ("faulty", "corrected")
    ]
    assert report["coverage"] == {
        "total_pairs": 3, "total_arms": 6, "common_successful_arms": 6, "common_complete_pairs": 3,
    }

    first, empty, workflow, *_ = report["runs"]
    assert {key: first[key] for key in ("source", "revision", "task_id")} == {
        "source": pairs[0].source, "revision": pairs[0].revision, "task_id": pairs[0].task_id,
    }
    assert first["findings"][0]["id"] == "F1"
    assert first["latency_seconds"] >= 0
    assert empty["status"] == "success"
    assert empty["findings"] == []
    assert empty["error"] is None
    assert workflow["findings"][0]["evidence"] == "Verbatim evidence"
    for aggregate in report["aggregates"].values():
        assert aggregate["status_counts"] == {"success": 6, "timeout": 0, "invalid_output": 0, "runtime_error": 0}
        assert aggregate["score"]["true_positives"] == 3
        assert aggregate["score"]["false_negatives"] == 0
        assert aggregate["common_score"] == aggregate["score"]
        assert aggregate["pair_outcomes"] == {pair.id: True for pair in pairs}
        assert aggregate["correct_pairs"] == aggregate["complete_pairs"] == aggregate["common_correct_pairs"] == 3
    json.dumps(report, allow_nan=False)


@pytest.mark.asyncio
async def test_distinguishes_errors_and_compares_only_common_successful_arms():
    first, second, _ = load_case_pairs(DEVELOPMENT_PAIRS)
    pairs = [first, second]
    expected = scripted_findings(pairs)

    async def single(request):
        source = request.files[0].content
        if source == second.faulty.request.files[0].content:
            raise TimeoutError("deadline expired")
        if source == second.corrected.request.files[0].content:
            return FindingList.model_validate_json('{"findings": "invalid"}')
        return FindingList(findings=expected[source])

    async def workflow(request):
        source = request.files[0].content
        if source == first.corrected.request.files[0].content:
            raise ValueError("model unavailable")
        return scripted_workflow(expected[source])

    report = await compare_pairs(pairs, single, workflow, **SETTINGS)
    runs = {(run["pair_id"], run["variant"], run["arm"]): run for run in report["runs"]}
    empty = runs[first.id, "single", "corrected"]
    assert empty["status"] == "success" and empty["findings"] == []
    for key, status, error_type in (
        ((first.id, "workflow", "corrected"), "runtime_error", "ValueError"),
        ((second.id, "single", "faulty"), "timeout", "TimeoutError"),
        ((second.id, "single", "corrected"), "invalid_output", "ValidationError"),
    ):
        run = runs[key]
        assert run["status"] == status
        assert run["error"]["type"] == error_type
        assert run["error"]["message"]
        assert run["findings"] is run["score"] is None
    assert report["coverage"] == {
        "total_pairs": 2, "total_arms": 4, "common_successful_arms": 1, "common_complete_pairs": 0,
    }
    single_aggregate = report["aggregates"]["single"]
    workflow_aggregate = report["aggregates"]["workflow"]
    assert single_aggregate["status_counts"] == {"success": 2, "timeout": 1, "invalid_output": 1, "runtime_error": 0}
    assert workflow_aggregate["status_counts"] == {"success": 3, "timeout": 0, "invalid_output": 0, "runtime_error": 1}
    assert single_aggregate["score"]["true_positives"] == 1
    assert workflow_aggregate["score"]["true_positives"] == 2
    assert single_aggregate["common_score"] == workflow_aggregate["common_score"]
    assert single_aggregate["common_score"]["true_positives"] == 1
    assert single_aggregate["pair_outcomes"] == {first.id: True, second.id: None}
    assert workflow_aggregate["pair_outcomes"] == {first.id: None, second.id: True}
    assert single_aggregate["common_correct_pairs"] == workflow_aggregate["common_correct_pairs"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("raise_structured_error", [False, True])
async def test_invalid_callback_output_is_not_a_successful_empty_review(raise_structured_error):
    pair = load_case_pairs(DEVELOPMENT_PAIRS)[0]

    async def single(_):
        if raise_structured_error:
            raise InvalidReviewOutput("Review is missing a required supervisor decision")
        return {"findings": []}

    async def workflow(_):
        return scripted_workflow([])

    report = await compare_pairs([pair], single, workflow, **SETTINGS)

    assert report["aggregates"]["single"]["status_counts"]["invalid_output"] == 2
    assert report["aggregates"]["workflow"]["status_counts"]["success"] == 2
    assert report["coverage"]["common_successful_arms"] == 0


@pytest.mark.asyncio
async def test_latency_excludes_time_waiting_for_a_slot(monkeypatch):
    pairs = load_case_pairs(DEVELOPMENT_PAIRS)[:1]
    clock = 0.0
    monkeypatch.setattr("benchmark.comparison.perf_counter", lambda: clock)

    async def single(_):
        nonlocal clock
        await asyncio.sleep(0)
        clock += 1
        return FindingList(findings=[])

    async def workflow(_):
        nonlocal clock
        await asyncio.sleep(0)
        clock += 1
        return scripted_workflow([])

    report = await compare_pairs(pairs, single, workflow, concurrency=1, **SETTINGS)

    assert clock == 4
    assert [run["latency_seconds"] for run in report["runs"]] == [1.0] * 4


@pytest.mark.asyncio
async def test_rejects_nonpositive_concurrency():
    async def unexpected_review(_):
        pytest.fail("A reviewer was invoked despite an invalid limit")

    with pytest.raises(ValueError, match="concurrency"):
        await compare_pairs([], unexpected_review, unexpected_review, concurrency=0, **SETTINGS)
