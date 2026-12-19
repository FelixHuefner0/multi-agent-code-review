import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from time import perf_counter

from pydantic import ValidationError

from code_review.schemas import CodeReview, Finding, FindingList, ReviewRequest
from observability.plugin import capture_metrics

from .cases import CasePair, CaseVersion
from .scoring import FindingScore, combine_scores, score_findings, score_pair

_ARMS = ("faulty", "corrected")
_STATUSES = ("success", "timeout", "invalid_output", "runtime_error")
type _Review = FindingList | CodeReview
type _Variant = tuple[Callable[[ReviewRequest], Awaitable[_Review]], type[_Review]]


class InvalidReviewOutput(ValueError):
    """The review response did not satisfy the structured output contract."""


@dataclass(frozen=True)
class _ReviewOutcome:
    status: str
    latency_seconds: float
    findings: Sequence[Finding] | None = None
    score: FindingScore | None = None
    error: dict[str, str] | None = None
    metrics: dict | None = None
    recommendation: str | None = None


async def _run_review(
    case: CaseVersion,
    reviewer: Callable[[ReviewRequest], Awaitable[_Review]],
    result_type: type[_Review],
    semaphore: asyncio.Semaphore,
    *,
    record_metrics: bool = False,
) -> _ReviewOutcome:
    request = case.request.model_copy(deep=True)
    async with semaphore:
        start = perf_counter()
        metrics = None
        try:
            with capture_metrics() if record_metrics else nullcontext() as metrics:
                result = await reviewer(request)
        except TimeoutError as exception:
            status, error = "timeout", exception
        except (ValidationError, InvalidReviewOutput) as exception:
            status, error = "invalid_output", exception
        except Exception as exception:  # noqa: BLE001 - Keep backend failures local to the individual review.
            status, error = "runtime_error", exception
        else:
            if isinstance(result, result_type):
                return _ReviewOutcome(
                    "success",
                    perf_counter() - start,
                    findings=result.findings,
                    score=score_findings(case.expected_findings, result.findings),
                    metrics=metrics,
                    recommendation=result.recommendation if isinstance(result, CodeReview) else None,
                )
            status = "invalid_output"
            error = TypeError(f"Expected {result_type.__name__}, got {type(result).__name__}")

        return _ReviewOutcome(
            status, perf_counter() - start, error={"type": type(error).__name__, "message": str(error)}, metrics=metrics
        )


def _score_dict(score: FindingScore) -> dict:
    return {
        **asdict(score),
        "precision": score.precision,
        "recall": score.recall,
        "f1": score.f1,
        "localization_accuracy": score.localization_accuracy,
    }


def _summarize_variant(
    variant: str,
    pairs: Sequence[CasePair],
    runs: dict[tuple[str, str, str], _ReviewOutcome],
    common_arms: set[tuple[str, str]],
    common_pairs: set[str],
) -> dict:
    status_counts = Counter()
    scores = []
    common_scores = []
    pair_outcomes: dict[str, bool | None] = {}
    for pair in pairs:
        faulty, corrected = (runs[pair.id, variant, arm] for arm in _ARMS)
        for arm, run in zip(_ARMS, (faulty, corrected), strict=True):
            status_counts[run.status] += 1
            if run.score is not None:
                scores.append(run.score)
                if (pair.id, arm) in common_arms:
                    common_scores.append(run.score)

        pair_outcomes[pair.id] = (
            score_pair(pair, faulty.findings, corrected.findings).correct
            if faulty.findings is not None and corrected.findings is not None else None
        )

    return {
        "status_counts": {status: status_counts[status] for status in _STATUSES},
        "score": _score_dict(combine_scores(scores)),
        "common_score": _score_dict(combine_scores(common_scores)),
        "pair_outcomes": pair_outcomes,
        "complete_pairs": sum(correct is not None for correct in pair_outcomes.values()),
        "correct_pairs": sum(correct is True for correct in pair_outcomes.values()),
        "common_correct_pairs": sum(pair_outcomes[pair_id] is True for pair_id in common_pairs),
    }


async def compare_pairs(
    pairs: Sequence[CasePair],
    single_reviewer: Callable[[ReviewRequest], Awaitable[FindingList]],
    full_workflow: Callable[[ReviewRequest], Awaitable[CodeReview]],
    *,
    model: str,
    reasoning_effort: str,
    git_commit: str,
    max_context_chars: int,
    concurrency: int = 2,
) -> dict:
    return await compare_variants(
        pairs,
        {"single": (single_reviewer, FindingList), "workflow": (full_workflow, CodeReview)},
        settings={
            "model": model,
            "reasoning_effort": reasoning_effort,
            "git_commit": git_commit,
            "max_context_chars": max_context_chars,
        },
        concurrency=concurrency,
    )


async def compare_variants(
    pairs: Sequence[CasePair],
    variants: Mapping[str, _Variant],
    *,
    settings: dict,
    concurrency: int,
    record_metrics: bool = False,
) -> dict:
    if concurrency < 1:
        raise ValueError("concurrency must be at least one")
    pairs_by_id = {pair.id: pair for pair in pairs}
    if len(pairs_by_id) != len(pairs):
        raise ValueError("Pair IDs must be unique")

    semaphore = asyncio.Semaphore(concurrency)
    jobs = [
        (pair.id, variant, arm, case, reviewer, result_type)
        for pair in pairs
        for variant, (reviewer, result_type) in variants.items()
        for arm, case in (("faulty", pair.faulty), ("corrected", pair.corrected))
    ]
    outcomes = await asyncio.gather(
        *(_run_review(case, reviewer, result_type, semaphore, record_metrics=record_metrics)
          for _, _, _, case, reviewer, result_type in jobs)
    )
    runs = {
        (pair_id, variant, arm): outcome
        for (pair_id, variant, arm, _, _, _), outcome in zip(jobs, outcomes, strict=True)
    }
    common_arms = {
        (pair.id, arm)
        for pair in pairs
        for arm in _ARMS
        if all(runs[pair.id, variant, arm].score is not None for variant in variants)
    }
    common_pairs = {pair.id for pair in pairs if all((pair.id, arm) in common_arms for arm in _ARMS)}

    records = []
    for (pair_id, variant, arm), run in runs.items():
        pair = pairs_by_id[pair_id]
        record = {
            "pair_id": pair_id,
            "source": pair.source,
            "revision": pair.revision,
            "task_id": pair.task_id,
            "variant": variant,
            "arm": arm,
            "status": run.status,
            "latency_seconds": run.latency_seconds,
            "findings": (
                [finding.model_dump(mode="json") for finding in run.findings] if run.findings is not None else None
            ),
            "error": run.error,
            "score": _score_dict(run.score) if run.score is not None else None,
        }
        if record_metrics:
            record.update(
                metrics=run.metrics or None,
                recommendation=run.recommendation,
                matched_reference_findings=(
                    score_findings(pair.faulty.expected_findings, run.findings).true_positives
                    if run.findings is not None else None
                ),
            )
        records.append(record)

    return {
        "settings": {**settings, "concurrency": concurrency},
        "runs": records,
        "aggregates": {
            variant: _summarize_variant(variant, pairs, runs, common_arms, common_pairs) for variant in variants
        },
        "coverage": {
            "total_pairs": len(pairs),
            "total_arms": len(pairs) * len(_ARMS),
            "common_successful_arms": len(common_arms),
            "common_complete_pairs": len(common_pairs),
        },
    }
