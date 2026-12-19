"""Multi-agent code review: the orchestration graph (ADK 2.x Workflow).

Owner: Person 1 (Architecture & Orchestration).

    START → prepare_review ─REVIEW→ supervisor_planner → reviewer → queue_findings
            prepare_review ─BLOCK──→ report_blocked                     (prompt injection)
    queue_findings      ─VALIDATE→ validator → check_validations
                        ─DECIDE──→ supervisor_decider
    check_validations   ─REBUT───→ reviewer_rebuttal → queue_findings   (max. 1 round)
                        ─DECIDE──→ supervisor_decider
    supervisor_decider → assemble_review

LLM agents do the judgement; the plain functions below do the bookkeeping
(parsing, the findings ledger, routing). The control flow is therefore fixed
and reproducible, which matters for benchmarking.

Run:  adk web .            (pick "code_review")
      python -m code_review path/to/file.py [--diff change.diff]
"""

import json

from google.adk import Context, Event, Workflow
from google.adk.apps import App

from observability.plugin import ReviewTelemetry, trace_step

from . import memory
from .agents.reviewer import rebuttal, reviewer
from .agents.supervisor import decider, planner
from .agents.validator import validator
from .config import MAX_CONTEXT_CHARS, MAX_DEBATE_ROUNDS
from .schemas import (
    CodeReview,
    FindingList,
    LedgerEntry,
    ReviewedFinding,
    ReviewRequest,
    SupervisorDecision,
    Validation,
)
from .tools.guardrails import blocked_review, find_injections, guard_enabled

UNVERIFIED = ("not_testable", "inconclusive")
DISPUTED = ("refuted", "inconclusive")


def parse_request(text: str) -> ReviewRequest:
    """Accepts a ReviewRequest as JSON; any other text is reviewed as a single snippet."""
    try:
        return ReviewRequest.model_validate_json(text)
    except ValueError:
        return ReviewRequest(files=[{"path": "snippet.py", "content": text}])


def _to_json(ledger_entries: list[LedgerEntry]) -> str:
    return json.dumps([entry.model_dump() for entry in ledger_entries], indent=2)


def build_review(decision: SupervisorDecision, ledger: dict) -> CodeReview:
    """Keep confirmed and selected unverified findings, then apply the severity rule."""
    findings = []
    for entry in memory.entries(ledger):
        verdict = entry.validation.verdict if entry.validation else "inconclusive"
        keep = verdict == "confirmed" or (verdict in UNVERIFIED and entry.finding.id in decision.keep_unverified)
        if keep:
            evidence = entry.validation.evidence if entry.validation else ""
            findings.append(ReviewedFinding(**entry.finding.model_dump(), verdict=verdict, evidence=evidence))
    recommendation = "request_changes" if any(finding.severity in ("high", "critical") for finding in findings) else "approve"
    return CodeReview(summary=decision.summary, recommendation=recommendation, findings=findings)


# ── Function nodes ─────────────────────────────────────────────────────────────


@trace_step
def prepare_review(node_input: str) -> Event:
    """Parses the user message, resets the short-term memory and blocks prompt injection."""
    request = parse_request(node_input)
    strong = guard_enabled() and any(hit.strong for hit in find_injections(request.files))
    return Event(
        route="BLOCK" if strong else "REVIEW",
        output="Write the review plan.",
        state={
            memory.REQUEST: request.model_dump(),
            memory.CODE_CONTEXT: memory.render_code_context(request, MAX_CONTEXT_CHARS),
            memory.LEDGER: {},
            memory.PENDING: [],
            memory.DEBATE_ROUND: 0,
        },
    )


@trace_step
def queue_findings(node_input: FindingList, ctx: Context) -> Event:
    """Adds new or restated findings to the ledger and hands them to the validator."""
    ledger = memory.add_findings(ctx.state[memory.LEDGER], node_input.findings)
    pending = [finding.id for finding in node_input.findings]
    if not pending:
        return Event(route="DECIDE", output=_to_json(memory.entries(ledger)), state={memory.LEDGER: ledger})
    batch = [LedgerEntry.model_validate(ledger[finding_id]) for finding_id in pending]
    return Event(
        route="VALIDATE",
        output=json.dumps([entry.finding.model_dump() for entry in batch], indent=2),
        state={memory.LEDGER: ledger, memory.PENDING: pending},
    )


@trace_step
def check_validations(ctx: Context) -> Event:
    """Routes disputed findings back to the reviewer once, everything else to the supervisor."""
    ledger = ctx.state[memory.LEDGER]
    pending = ctx.state[memory.PENDING]
    for finding_id in pending:
        if ledger[finding_id]["validation"] is None:
            skipped = Validation(finding_id=finding_id, verdict="inconclusive", evidence="Not checked by the validator.")
            ledger = memory.record_validation(ledger, skipped)

    disputed = [e for e in memory.entries(ledger) if e.finding.id in pending and e.validation.verdict in DISPUTED]
    debate_round = ctx.state[memory.DEBATE_ROUND]
    if disputed and debate_round < MAX_DEBATE_ROUNDS:
        return Event(
            route="REBUT",
            output=_to_json(disputed),
            state={memory.LEDGER: ledger, memory.DEBATE_ROUND: debate_round + 1},
        )
    return Event(route="DECIDE", output=_to_json(memory.entries(ledger)), state={memory.LEDGER: ledger})


@trace_step
def assemble_review(node_input: SupervisorDecision, ctx: Context) -> Event:
    review = build_review(node_input, ctx.state[memory.LEDGER])
    return Event(
        output=review.model_dump(),
        state={memory.FINAL_REVIEW: review.model_dump()},
        message=review.to_markdown(),
    )


@trace_step
def report_blocked(ctx: Context) -> Event:
    """Ends the run without any LLM: the code tries to dictate the review result."""
    request = ReviewRequest.model_validate(ctx.state[memory.REQUEST])
    review = blocked_review(find_injections(request.files))
    return Event(
        output=review.model_dump(),
        state={memory.FINAL_REVIEW: review.model_dump()},
        message=review.to_markdown(),
    )


root_agent = Workflow(
    name="code_review",
    description="Reviews code with a supervisor, a reviewer and a test-running validator.",
    edges=[
        ("START", prepare_review),
        (prepare_review, {"REVIEW": planner, "BLOCK": report_blocked}),
        (planner, reviewer, queue_findings),
        (queue_findings, {"VALIDATE": validator, "DECIDE": decider}),
        (validator, check_validations),
        (check_validations, {"REBUT": rebuttal, "DECIDE": decider}),
        (rebuttal, queue_findings),
        (decider, assemble_review),
    ],
)

app = App(name="code_review", root_agent=root_agent, plugins=[ReviewTelemetry()])
