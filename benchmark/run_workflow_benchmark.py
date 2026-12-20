"""Compare direct FH Lion or i7 inference against Codex on the HumanEvalFix workflow pilot."""

import argparse
import asyncio
import json
import re
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import partial
from os import environ
from pathlib import Path
from posixpath import normpath
from statistics import median
from typing import Literal
from unittest.mock import patch
from urllib.parse import urlsplit

from google.adk.models.base_llm import BaseLlm
from google.adk.tools import ToolContext

from code_review import memory
from code_review.agent import root_agent
from code_review.agents.validator import validator
from code_review.config import MAX_CONTEXT_CHARS, get_model
from code_review.runner import review
from code_review.schemas import CodeReview, Finding, ReviewRequest
from code_review.tools import validation_tools

from .cases import CasePair, load_case_pairs
from .codex_model import CodexLlm
from .comparison import compare_variants
from .run_comparison import (
    _WORKFLOW_CHECKS,
    DEVELOPMENT_MANIFEST,
    _as_validator_test,
    _benchmark_settings,
    _run_validator_test,
)

DEFAULT_OUTPUT = Path("benchmark/results/fh-codex-workflow-pilot.json")
I7_OUTPUT = Path("benchmark/results/final-workflow-i7-terra61-low.json")
_FH_HOST = "lion.aida.cs.technikum-wien.at"
_I7_MODEL = "Qwen3-14B-Q4_K_M-64K"
_I7_QWEN_9B_MODEL = "Qwen3.5-9B-Q8_0"
_I7_API_BASE = "http://127.0.0.1:18080/v1"


@dataclass(frozen=True)
class _CheckScope:
    file: str
    lines: range
    claim: re.Pattern[str]
    out_of_scope: re.Pattern[str] | None = None

    def covers(self, finding: Finding) -> bool:
        claim = " ".join(f"{finding.title} {finding.explanation}".replace("`", "").casefold().split())
        return (
            finding.category == "correctness"
            and normpath(finding.file.replace("\\", "/")) == self.file
            and finding.line in self.lines
            and self.claim.search(claim) is not None
            and (self.out_of_scope is None or self.out_of_scope.search(claim) is None)
        )


# These scopes describe the prepared probes. Reference findings stay in the scorer.
_CHECK_SCOPES = {
    "humanevalfix-python-99": _CheckScope(
        "closest_integer.py", range(10, 15),
        re.compile(
            r"\bround(?:s|ed|ing)? (?:half[- ]integers? |ties |them )?towards? zero\b"
            r"|\b(?:floor and ceil|ceil and floor|floor/ceil) (?:are )?(?:swapped|reversed)\b"
            r"|\bfloor (?:for|on) positive\b[^.!?]*\bceil (?:for|on) negative\b"
        ),
        re.compile(
            r"\b(?:scientific notation|exponential notation|whitespace|trailing (?:zeros?|spaces?))\b"
            r"|\b(?:uses?|calls?|using|calling) (?:python(?:'s)? )?round\s*\("
        ),
    ),
    "humanevalfix-python-123": _CheckScope(
        "get_odd_collatz.py", range(9, 11),
        re.compile(
            r"\b(?:n\s*\*\s*2|2\s*(?:\*\s*)?n)\s*\+\s*1\b"
            r"|\b(?:multiplies by 2 instead of 3|doubles the odd (?:value|term))\b"
        ),
    ),
    "humanevalfix-python-103": _CheckScope(
        "rounded_avg.py", range(7, 8),
        re.compile(
            r"\b(?:divides by|divisor is|denominator is) m\s*-\s*n\b(?!\s*\+)"
            r"|\b(?:denominator|divisor) (?:omits|misses) (?:the )?\+\s*1\b"
        ),
        re.compile(r"\b(?:division by zero|zerodivisionerror|n\s*(?:==|equals)\s*m)\b"),
    ),
}

# Keep the pilot's input and line budget. A bound violation is an assertion
# failure so a passing check on the corrected version has no exception handler.
_COLLATZ_ASSERTION = """\
import sys

from get_odd_collatz import get_odd_collatz

steps_left = 100


def trace_step(frame, event, arg):
    global steps_left
    if frame.f_code is get_odd_collatz.__code__ and event == "line":
        steps_left -= 1
        assert steps_left > 0, "Collatz step budget exceeded."
    return trace_step


try:
    sys.settrace(trace_step)
    observed = get_odd_collatz(5)
finally:
    sys.settrace(None)
assert observed == [1, 5]
"""


@contextmanager
def _temporary_settings(settings: dict[str, str]) -> Iterator[None]:
    # Restoring the entire environment can drop unrelated empty values on Windows.
    previous = {key: environ.get(key) for key in settings}
    try:
        environ.update(settings)
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                environ.pop(key, None)
            else:
                environ[key] = value


def _fh_lion_model() -> BaseLlm:
    model = environ.get("MODEL", "")
    endpoint = environ.get("LLM_API_BASE", "")
    key = environ.get("LLM_API_KEY", "")
    address = urlsplit(endpoint)
    if address.scheme != "https" or address.hostname != _FH_HOST or not model.startswith("openai/"):
        raise ValueError("Configure the FH Lion MODEL and HTTPS LLM_API_BASE from .env.example.")
    if not key or key == "your_lion_api_key_here":
        raise ValueError("Set the FH Lion LLM_API_KEY in the local .env.")
    # One model is measured at a time. Use the FH preset even if role overrides are configured.
    with _temporary_settings({"REVIEWER_MODEL": model, "REVIEWER_API_BASE": endpoint, "REVIEWER_API_KEY": key}):
        return get_model("reviewer")


def _i7_model(model_id: str = _I7_MODEL) -> BaseLlm:
    # The OpenAI-compatible client requires a key. The local endpoint uses
    # SSH authentication, so never pass the configured FH or OpenAI credential.
    with _temporary_settings({
        "REVIEWER_MODEL": f"openai/{model_id}",
        "REVIEWER_API_BASE": _I7_API_BASE,
        "REVIEWER_API_KEY": "i7-local-benchmark",
    }):
        return get_model("reviewer")


def _fixture_checks(pairs: list[CasePair]) -> dict[str, tuple[str, str, _CheckScope]]:
    if {pair.id for pair in pairs} != _CHECK_SCOPES.keys():
        raise ValueError("The workflow benchmark expects the three HumanEvalFix pilot pairs.")
    checks = {}
    for pair in pairs:
        _, description, probe = _WORKFLOW_CHECKS[pair.id]
        script = _COLLATZ_ASSERTION if pair.id == "humanevalfix-python-123" else _as_validator_test(probe)
        for case in (pair.faulty, pair.corrected):
            checks[case.request.model_dump_json()] = description, script, _CHECK_SCOPES[pair.id]
    return checks


async def _review_fixture(
    request: ReviewRequest, *, model: BaseLlm, checks: dict[str, tuple[str, str, _CheckScope]],
    wsl_distribution: str | None,
) -> CodeReview:
    request_key = request.model_dump_json()
    description, script, scope = checks[request_key]

    def run_benchmark_test(finding_id: str, tool_context: ToolContext) -> dict:
        """Run the prepared arithmetic check for a matching correctness finding.

        Args:
            finding_id: ID of the finding the prepared check covers.
        """
        supplied = ReviewRequest.model_validate(tool_context.state[memory.REQUEST])
        entry = tool_context.state[memory.LEDGER].get(finding_id)
        if supplied.model_dump_json() != request_key or entry is None:
            return {"finding_id": finding_id, "error": "The check requires an existing finding on the pilot input."}
        if not scope.covers(Finding.model_validate(entry["finding"])):
            return validation_tools.mark_not_testable(
                finding_id, "The prepared benchmark check does not exercise this finding's claim.", tool_context,
            )
        return validation_tools.run_test(finding_id, script, tool_context)

    instruction = (
        "You validate the supplied findings. Use run_benchmark_test if the prepared arithmetic check covers "
        "the finding. Provide its ID. For other findings, use mark_not_testable with a short reason. "
        "You may use static_analysis to consult Ruff. Summarize the verdicts after processing the findings.\n\n"
        f"Prepared check: {description}\n\nCode under review:\n{{{memory.CODE_CONTEXT}}}"
    )
    # The comparator runs requests sequentially so this temporary graph configuration is isolated per review.
    with ExitStack() as context:
        for node in root_agent.graph.nodes:
            if hasattr(node, "model"):
                context.enter_context(patch.object(node, "model", model))
            if node.name == validator.name:
                context.enter_context(patch.object(node, "instruction", instruction))
                context.enter_context(patch.object(node, "tools", [
                    run_benchmark_test, validation_tools.mark_not_testable, validation_tools.static_analysis,
                ]))
        context.enter_context(patch.object(
            validation_tools, "run_python", partial(_run_validator_test, wsl_distribution=wsl_distribution)
        ))
        return await review(request)


def _presentation_summary(report: dict) -> dict:
    names = tuple(report["settings"]["profiles"])
    successful = {
        name: {(row["pair_id"], row["arm"]): row for row in report["runs"]
               if row["variant"] == name and row["status"] == "success"}
        for name in names
    }
    common = set.intersection(*(set(runs) for runs in successful.values()))
    common_tokens = {
        arm for arm in common if all(
            (metrics := runs[arm]["metrics"])
            and metrics["usage_reported_calls"] == metrics["model_calls"]
            and metrics["total_tokens"] is not None
            for runs in successful.values()
        )
    }
    profiles = {}
    for name in names:
        matched = [successful[name][key] for key in common]
        profiles[name] = {
            "matched_faulty_targets": sum(row["matched_reference_findings"] for row in matched if row["arm"] == "faulty"),
            "repeated_corrected_targets": sum(
                row["matched_reference_findings"] for row in matched if row["arm"] == "corrected"
            ),
            "median_latency_seconds": round(median(row["latency_seconds"] for row in matched), 3) if matched else None,
            "total_tokens": (
                sum(successful[name][key]["metrics"]["total_tokens"] for key in common_tokens) if common_tokens else None
            ),
        }
    return {
        "common_faulty_versions": sum(arm == "faulty" for _, arm in common),
        "common_corrected_versions": sum(arm == "corrected" for _, arm in common),
        "common_versions_with_complete_tokens": len(common_tokens),
        "profiles": profiles,
    }


def run(
    wsl_distribution: str | None, *, codex_model: str, codex_reasoning: str, peer: Literal["fh-lion", "i7"] = "fh-lion",
) -> dict:
    if peer == "i7":
        peer_name, peer_model = "i7", _i7_model()
        peer_profile = {
            "model": _I7_MODEL, "reasoning_effort": "server_default",
            "api_base": _I7_API_BASE, "transport": "chat_completions_over_ssh",
        }
    else:
        peer_name, peer_model = "fh_lion", _fh_lion_model()
        peer_profile = {"model": peer_model.model, "reasoning_effort": "provider_default"}
    codex = CodexLlm(model=codex_model, reasoning_effort=codex_reasoning)
    pairs = load_case_pairs(DEVELOPMENT_MANIFEST)
    checks = _fixture_checks(pairs)
    settings = _benchmark_settings(wsl_distribution)
    settings.update(
        max_context_chars=MAX_CONTEXT_CHARS,
        long_term_memory="off",
        validator_test_source="curated_humanevalfix_checks_with_bounded_collatz_assertion",
        profiles={
            peer_name: peer_profile,
            "codex": {"model": codex.model, "reasoning_effort": codex.reasoning_effort},
        },
    )
    variants = {
        name: (partial(_review_fixture, model=model, checks=checks, wsl_distribution=wsl_distribution), CodeReview)
        for name, model in ((peer_name, peer_model), ("codex", codex))
    }
    with _temporary_settings({"SANDBOX": "docker", "LONG_TERM_MEMORY": "off"}):
        report = asyncio.run(compare_variants(pairs, variants, settings=settings, concurrency=1, record_metrics=True))
    report["presentation"] = _presentation_summary(report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--peer", choices=("fh-lion", "i7"), default="fh-lion")
    parser.add_argument("--wsl-distribution", help="Ubuntu WSL distribution running Docker on Windows.")
    parser.add_argument("--codex-model", default="gpt-6.1-terra")
    parser.add_argument("--codex-reasoning", default="low")
    parser.add_argument("--output", type=Path, help="Local report path. Defaults to a separate file for each peer.")
    args = parser.parse_args()
    output = args.output or (I7_OUTPUT if args.peer == "i7" else DEFAULT_OUTPUT)
    if output.exists():
        parser.error("The output already exists. Choose a new --output path for this run.")
    try:
        report = run(
            args.wsl_distribution, codex_model=args.codex_model, codex_reasoning=args.codex_reasoning, peer=args.peer,
        )
    except ValueError as error:
        parser.error(str(error))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(f"Results saved to {output}")
    print(json.dumps(report["presentation"], indent=2))


if __name__ == "__main__":
    main()
