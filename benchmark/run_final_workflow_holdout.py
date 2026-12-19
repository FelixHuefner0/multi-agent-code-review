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
from .run_workflow_benchmark import _I7_MODEL, _i7_model, _review_fixture, _temporary_settings

PROFILES = {"terra": "gpt-6.1-terra", "sonnet": "claude-sonnet-5-5", "sol": "gpt-6.2-sol", "qwen": _I7_MODEL}
TIMEOUT_SECONDS = 180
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
    async def acompletion(self, *args, **kwargs):
        kwargs["extra_body"] = {**(kwargs.get("extra_body") or {}), **_NO_THINKING}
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


async def run_shard(
    profile: str, shard: int, shards: int, output: Path, *, git_head: str, resume: bool,
    retry_sources: tuple[Path, ...] = (),
) -> None:
    pairs = load_holdout_pairs()
    checks = build_functional_checks(pairs)
    selected = pairs[shard::shards]
    if profile == "qwen":
        model = _i7_model()
        model.llm_client = _NoThinkingClient()
        model_settings = {"reasoning_effort": "none", "thinking_request_options": _NO_THINKING,
                          "model_call_timeout_seconds": None}
    else:
        model_class = ClaudeLlm if profile == "sonnet" else CodexLlm
        model = model_class(model=PROFILES[profile], reasoning_effort="low")
        model_settings = {"reasoning_effort": model.reasoning_effort, "model_call_timeout_seconds": model.timeout_seconds}
    slots = [(pair, arm, case) for pair in selected for arm, case in (("faulty", pair.faulty), ("corrected", pair.corrected))]
    if retry_sources:
        failures = set()
        for source in retry_sources:
            previous = json.loads(source.read_text(encoding="utf-8"))
            source_settings = previous["settings"]
            if (source_settings["model"], source_settings["reasoning_effort"], source_settings["timeout_seconds"],
                    source_settings["reviewer_instruction"]) != (
                    model.model, model_settings["reasoning_effort"], TIMEOUT_SECONDS, reviewer.instruction):
                raise ValueError(f"Retry settings differ from the original run in {source}.")
            failures.update((row["pair_id"], row["arm"]) for row in previous["runs"] if row["status"] == "invalid_output")
        slots = [(pair, arm, case) for pair, arm, case in slots if (pair.id, arm) in failures]
        if not slots:
            raise ValueError("No recorded invalid outputs match this shard.")
    settings = {
        "model": model.model, **model_settings, "timeout_seconds": TIMEOUT_SECONDS,
        "git_head": git_head,
        "sha256": {
            name: hashlib.sha256(Path(name).read_bytes()).hexdigest()
            for name in (
                "code_review/agent.py", "code_review/agents/reviewer.py", "code_review/agents/validator.py",
                "code_review/agents/supervisor.py", "code_review/tools/validation_tools.py",
                "benchmark/run_final_workflow_holdout.py", "benchmark/run_workflow_benchmark.py",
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
    report = {"settings": settings, "runs": []}
    if output.exists():
        if not resume:
            raise FileExistsError(output)
        report = json.loads(output.read_text(encoding="utf-8"))
        if report["settings"] != settings:
            raise ValueError("Cannot resume a shard with different workflow settings.")
    complete = {(row["pair_id"], row["arm"]) for row in report["runs"]}
    output.parent.mkdir(parents=True, exist_ok=True)
    _write_checkpoint(output, report)
    print(json.dumps({"event": "started", "model": model.model, "shard": shard,
                      "requested_reviews": len(slots), "already_recorded": len(complete)}), flush=True)

    async def review_one(request: ReviewRequest) -> CodeReview:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            if request.model_dump_json() in checks:
                return await _review_fixture(request, model=model, checks=checks, wsl_distribution="Ubuntu")
            return await _review_static(request, model)

    with _temporary_settings({
        "SANDBOX": "docker", "LONG_TERM_MEMORY": "off", "REVIEW_OTLP_TRACES_ENDPOINT": "",
        "LANGFUSE_PROJECT_ID": "", "LANGFUSE_PUBLIC_KEY": "", "LANGFUSE_SECRET_KEY": "",
    }):
        for pair, arm, case in slots:
            if (pair.id, arm) in complete:
                continue
            outcome = await _run_review(case, review_one, CodeReview, asyncio.Semaphore(1), record_metrics=True)
            row = {
                "pair_id": pair.id, "task": pair.task_id, "source": pair.source, "arm": arm,
                "status": outcome.status, "latency_seconds": round(outcome.latency_seconds, 3),
                "recommendation": outcome.recommendation, "metrics": outcome.metrics, "error": outcome.error,
                "score": _score_dict(outcome.score) if outcome.score else None,
                "findings": [item.model_dump(mode="json") for item in outcome.findings]
                if outcome.findings is not None else None,
            }
            report["runs"].append(row)
            _write_checkpoint(output, report)
            print(json.dumps({"event": "review_complete", "model": model.model, "pair_id": pair.id,
                              "arm": arm, "status": outcome.status, "recorded": len(report["runs"]),
                              "latency_seconds": row["latency_seconds"]}), flush=True)
    print(json.dumps({"event": "finished", "model": model.model, "shard": shard,
                      "recorded": len(report["runs"])}), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=PROFILES, default="terra")
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--retry-from", type=Path, action="append", default=[],
                        help="Retry only invalid outputs recorded in these prior checkpoints.")
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()
    if not 0 <= args.shard < args.shards:
        parser.error("Require 0 <= --shard < --shards.")
    if args.validate_only:
        pairs = load_holdout_pairs()
        checks = build_functional_checks(pairs)
        print(f"Validated {len(pairs)} pairs and {len(checks)} versions with prepared functional checks.")
        return
    if args.output is None:
        parser.error("--output is required when running reviews.")
    git_head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, timeout=10).strip()
    asyncio.run(run_shard(args.profile, args.shard, args.shards, args.output, git_head=git_head, resume=args.resume,
                          retry_sources=tuple(args.retry_from)))


if __name__ == "__main__":
    main()
