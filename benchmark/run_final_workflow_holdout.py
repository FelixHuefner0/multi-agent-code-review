"""Run the complete workflow on the fixed 40-pair holdout."""

import argparse
import asyncio
import hashlib
import json
import subprocess
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from google.adk.models.base_llm import BaseLlm
from google.adk.models.lite_llm import LiteLLMClient

from code_review.agent import root_agent
from code_review.agents.reviewer import rebuttal, reviewer
from code_review.agents.validator import STATIC_VALIDATION_INSTRUCTION, STATIC_VALIDATION_TOOLS, validator
from code_review.runner import review
from code_review.schemas import CodeReview, ReviewRequest

from .claude_model import ClaudeLlm
from .codex_model import CodexLlm
from .comparison import _run_review, _score_dict
from .holdout_workflow_checks import build_functional_checks
from .run_holdout import load_holdout_pairs
from .run_workflow_benchmark import _I7_MODEL, _I7_QWEN_9B_MODEL, _i7_model, _review_fixture, _temporary_settings

PROFILES = {
    "terra": ("gpt-6.1-terra", "low"),
    "sonnet": ("claude-sonnet-5-5", "low"),
    "sol": ("gpt-6.2-sol", "low"),
    "luna-low": ("gpt-6-luna", "low"),
    "luna-max": ("gpt-6-luna", "max"),
    "qwen": (_I7_MODEL, "none"),
    "qwen-9b": (_I7_QWEN_9B_MODEL, "none"),
}
TIMEOUT_SECONDS = 180
_RETRYABLE_STATUSES = {"timeout", "invalid_output", "runtime_error"}
_RUNNER_PATH = "benchmark/run_final_workflow_holdout.py"
_NO_THINKING = {
    "chat_template_kwargs": {"enable_thinking": False},
    "reasoning_budget_tokens": 0,
    "reasoning_budget_message": "",
}
_DEFENSIVE_REVIEW = (
    "\nFor security findings, limit the review to static analysis, impact, and remediation. "
    "Do not produce attack payloads or reproduction instructions."
)


class _NoThinkingClient(LiteLLMClient):
    def __init__(self, timeout_seconds: int | None = None):
        self.timeout_seconds = timeout_seconds

    async def acompletion(self, *args, **kwargs):
        kwargs["extra_body"] = {**(kwargs.get("extra_body") or {}), **_NO_THINKING}
        if self.timeout_seconds is not None:
            kwargs["timeout"] = self.timeout_seconds
        return await super().acompletion(*args, **kwargs)


async def _review_static(request: ReviewRequest, model: BaseLlm) -> CodeReview:
    """Use the production workflow with static tools only for security fixtures."""
    with ExitStack() as context:
        for node in root_agent.graph.nodes:
            if hasattr(node, "model"):
                context.enter_context(patch.object(node, "model", model))
            if node.name == validator.name:
                context.enter_context(patch.object(node, "instruction", STATIC_VALIDATION_INSTRUCTION))
                context.enter_context(patch.object(node, "tools", STATIC_VALIDATION_TOOLS))
            if node.name in (reviewer.name, rebuttal.name):
                context.enter_context(patch.object(node, "instruction", node.instruction + _DEFENSIVE_REVIEW))
        return await review(request)


def _write_checkpoint(path: Path, payload: dict) -> None:
    checkpoint = path.with_suffix(".json.tmp")
    checkpoint.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    checkpoint.replace(path)


def _slot_key(row: dict) -> tuple[str, str]:
    return row["pair_id"], row["arm"]


def _continue_checkpoint(source: Path, settings: dict, slot_keys: set[tuple[str, str]]) -> dict:
    previous = json.loads(source.read_text(encoding="utf-8"))
    original = previous["settings"]
    adjustable = {"git_head", "sha256", "timeout_seconds", "model_call_timeout_seconds", "continue_from", "retry_failed_once"}
    if ({key: value for key, value in original.items() if key not in adjustable} !=
            {key: value for key, value in settings.items() if key not in adjustable} or
            {path: digest for path, digest in original["sha256"].items() if path != _RUNNER_PATH} !=
            {path: digest for path, digest in settings["sha256"].items() if path != _RUNNER_PATH}):
        raise ValueError(f"Workflow settings differ from the checkpoint in {source}.")
    if not {_slot_key(row) for row in previous["runs"]} <= slot_keys:
        raise ValueError(f"Checkpoint contains reviews outside this shard: {source}.")
    return {
        "settings": settings,
        "runs": [{"timeout_seconds": original["timeout_seconds"], "attempt": 1, **row} for row in previous["runs"]],
        "previous_attempts": previous.get("previous_attempts", []),
    }


async def run_shard(
    profile: str, shard: int, shards: int, output: Path, *, git_head: str, resume: bool,
    retry_sources: tuple[Path, ...] = (), timeout_seconds: int = TIMEOUT_SECONDS,
    continue_from: Path | None = None, retry_failed_once: bool = False,
) -> None:
    pairs = load_holdout_pairs()
    checks = build_functional_checks(pairs)
    selected = pairs[shard::shards]
    model_timeout = timeout_seconds if timeout_seconds != TIMEOUT_SECONDS else None
    model_id, effort = PROFILES[profile]
    if profile in ("qwen", "qwen-9b"):
        model = _i7_model(model_id)
        model.llm_client = _NoThinkingClient(model_timeout)
        model_settings = {"reasoning_effort": effort, "thinking_request_options": _NO_THINKING,
                          "model_call_timeout_seconds": model_timeout}
    else:
        model_class = ClaudeLlm if profile == "sonnet" else CodexLlm
        model = model_class(model=model_id, reasoning_effort=effort)
        if model_timeout is not None:
            model.timeout_seconds = model_timeout
        model_settings = {"reasoning_effort": model.reasoning_effort, "model_call_timeout_seconds": model.timeout_seconds}
    slots = [(pair, arm, case) for pair in selected for arm, case in (("faulty", pair.faulty), ("corrected", pair.corrected))]
    if retry_sources:
        failures = set()
        for source in retry_sources:
            previous = json.loads(source.read_text(encoding="utf-8"))
            source_settings = previous["settings"]
            if (source_settings["model"], source_settings["reasoning_effort"], source_settings["timeout_seconds"],
                    source_settings["reviewer_instruction"]) != (
                    model.model, model_settings["reasoning_effort"], timeout_seconds, reviewer.instruction):
                raise ValueError(f"Retry settings differ from the original run in {source}.")
            failures.update((row["pair_id"], row["arm"]) for row in previous["runs"] if row["status"] == "invalid_output")
        slots = [(pair, arm, case) for pair, arm, case in slots if (pair.id, arm) in failures]
        if not slots:
            raise ValueError("No recorded invalid outputs match this shard.")
    settings = {
        "model": model.model, **model_settings, "timeout_seconds": timeout_seconds,
        "git_head": git_head,
        "sha256": {
            name: hashlib.sha256(Path(name).read_bytes()).hexdigest()
            for name in (
                "code_review/agent.py", "code_review/agents/reviewer.py", "code_review/agents/validator.py",
                "code_review/agents/supervisor.py", "code_review/tools/validation_tools.py",
                _RUNNER_PATH, "benchmark/run_workflow_benchmark.py",
                "benchmark/holdout_workflow_checks.py", "benchmark/codex_model.py", "benchmark/claude_model.py",
            )
        },
        "reviewer_instruction": reviewer.instruction, "shard": shard, "shards": shards,
        "datasets": {"HumanEvalFix": "prepared functional checks", "SWR-Bench": "prepared functional checks",
                     "CWEval": "defensive static review"},
        "pair_ids": list(dict.fromkeys(pair.id for pair, _, _ in slots)),
        "long_term_memory": "off",
    }
    if retry_sources:
        settings["retry_sources"] = [str(source) for source in retry_sources]
    if continue_from is not None:
        if output.resolve() == continue_from.resolve():
            raise ValueError("Continuation requires a separate output file.")
        settings["continue_from"] = str(continue_from)
    if retry_failed_once:
        settings["retry_failed_once"] = True
    report = {"settings": settings, "runs": [], "previous_attempts": []}
    if output.exists():
        if not resume:
            raise FileExistsError(output)
        report = json.loads(output.read_text(encoding="utf-8"))
        if report["settings"] != settings:
            raise ValueError("Cannot resume a shard with different workflow settings.")
    elif continue_from is not None:
        report = _continue_checkpoint(continue_from, settings, {(pair.id, arm) for pair, arm, _ in slots})
    recorded = {_slot_key(row): row for row in report["runs"]}
    output.parent.mkdir(parents=True, exist_ok=True)
    _write_checkpoint(output, report)
    print(json.dumps({"event": "started", "model": model.model, "shard": shard,
                      "requested_reviews": len(slots), "already_recorded": len(recorded),
                      "timeout_seconds": timeout_seconds}), flush=True)

    async def review_one(request: ReviewRequest) -> CodeReview:
        async with asyncio.timeout(timeout_seconds):
            if request.model_dump_json() in checks:
                return await _review_fixture(request, model=model, checks=checks, wsl_distribution="Ubuntu")
            return await _review_static(request, model)

    with _temporary_settings({
        "SANDBOX": "docker", "LONG_TERM_MEMORY": "off", "REVIEW_OTLP_TRACES_ENDPOINT": "",
        "LANGFUSE_PROJECT_ID": "", "LANGFUSE_PUBLIC_KEY": "", "LANGFUSE_SECRET_KEY": "",
    }):
        semaphore = asyncio.Semaphore(1)
        for attempt in range(1, 3 if retry_failed_once else 2):
            for pair, arm, case in slots:
                key = (pair.id, arm)
                previous = recorded.get(key)
                if previous is not None and (
                    previous["status"] not in _RETRYABLE_STATUSES or previous.get("attempt", 1) >= attempt
                ):
                    continue
                outcome = await _run_review(case, review_one, CodeReview, semaphore, record_metrics=True)
                row = {
                    "pair_id": pair.id, "task": pair.task_id, "source": pair.source, "arm": arm,
                    "attempt": attempt, "timeout_seconds": timeout_seconds,
                    "status": outcome.status, "latency_seconds": round(outcome.latency_seconds, 3),
                    "recommendation": outcome.recommendation, "metrics": outcome.metrics, "error": outcome.error,
                    "score": _score_dict(outcome.score) if outcome.score else None,
                    "findings": [item.model_dump(mode="json") for item in outcome.findings]
                    if outcome.findings is not None else None,
                }
                if previous is not None:
                    report["previous_attempts"].append(previous)
                recorded[key] = row
                report["runs"] = list(recorded.values())
                _write_checkpoint(output, report)
                print(json.dumps({"event": "review_complete", "model": model.model, "pair_id": pair.id,
                                  "arm": arm, "attempt": attempt, "status": outcome.status,
                                  "recorded": len(recorded), "latency_seconds": row["latency_seconds"]}), flush=True)
    print(json.dumps({"event": "finished", "model": model.model, "shard": shard,
                      "recorded": len(report["runs"])}), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=PROFILES, default="terra")
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--timeout-seconds", type=int, default=TIMEOUT_SECONDS, help="Deadline per workflow review.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--continue-from", type=Path, help="Seed a new output from a checkpoint for this shard.")
    source.add_argument("--retry-from", type=Path, action="append", default=[],
                        help="Retry only invalid outputs recorded in these prior checkpoints.")
    parser.add_argument("--retry-failed-once", action="store_true", help="Retry technical failures once after the first pass.")
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()
    if not 0 <= args.shard < args.shards:
        parser.error("Require 0 <= --shard < --shards.")
    if args.timeout_seconds <= 0:
        parser.error("--timeout-seconds must be positive.")
    if args.validate_only:
        pairs = load_holdout_pairs()
        checks = build_functional_checks(pairs)
        print(f"Validated {len(pairs)} pairs and {len(checks)} versions with prepared functional checks.")
        return
    if args.output is None:
        parser.error("--output is required when running reviews.")
    git_head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, timeout=10).strip()
    asyncio.run(run_shard(args.profile, args.shard, args.shards, args.output, git_head=git_head, resume=args.resume,
                          retry_sources=tuple(args.retry_from), timeout_seconds=args.timeout_seconds,
                          continue_from=args.continue_from, retry_failed_once=args.retry_failed_once))


if __name__ == "__main__":
    main()
