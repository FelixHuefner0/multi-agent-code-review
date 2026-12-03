"""Short-term memory: what one review run keeps in ADK session state.

Three ideas, all plain Python so they can be tested without an LLM:

1. Fixed state keys. Agents read state through `{key}` placeholders in their
   instructions and never see each other's conversation (context isolation).
2. A findings ledger with a reducer. Every validation result is merged into
   one dict keyed by finding id, so later steps see the latest verdict per
   finding instead of a growing chat transcript.
3. A context budget. The code shown to the agents is cut to MAX_CONTEXT_CHARS,
   diff and changed files first, so small local models do not overflow.
"""

from .schemas import Finding, LedgerEntry, ReviewRequest, Validation

# ── State keys ─────────────────────────────────────────────────────────────────
REQUEST = "review_request"          # ReviewRequest as dict
CODE_CONTEXT = "code_context"       # budgeted Markdown rendering of the request
LEDGER = "findings_ledger"          # dict[finding_id, LedgerEntry as dict]
PENDING = "pending_validation"      # finding ids the validator checks in this round
DEBATE_ROUND = "debate_round"       # int, how many rebuttal rounds have run
FINAL_REVIEW = "final_review"       # CodeReview as dict


# ── Ledger reducer ─────────────────────────────────────────────────────────────


def add_findings(ledger: dict, findings: list[Finding]) -> dict:
    """Adds or replaces findings. A replaced finding loses its old validation."""
    updated = dict(ledger)
    for finding in findings:
        updated[finding.id] = LedgerEntry(finding=finding).model_dump()
    return updated


def record_validation(ledger: dict, validation: Validation) -> dict:
    """Stores the verdict for one finding. Unknown ids are ignored."""
    if validation.finding_id not in ledger:
        return ledger
    entry = LedgerEntry.model_validate(ledger[validation.finding_id])
    entry.validation = validation
    return {**ledger, validation.finding_id: entry.model_dump()}


def entries(ledger: dict) -> list[LedgerEntry]:
    return [LedgerEntry.model_validate(value) for value in ledger.values()]


# ── Context budget ─────────────────────────────────────────────────────────────


def _numbered(content: str) -> str:
    return "\n".join(f"{number:4d} | {line}" for number, line in enumerate(content.splitlines(), 1))


def render_code_context(request: ReviewRequest, max_chars: int) -> str:
    """Renders the request as Markdown with line numbers, within a character budget.

    Order: description, diff, then the files touched by the diff, then the rest.
    Whatever does not fit is replaced by a short note, so the agents know it exists.
    """
    sections = []
    if request.description:
        sections.append(f"## Description\n{request.description}")
    if request.diff:
        sections.append(f"## Diff\n```diff\n{request.diff}\n```")

    changed = [f for f in request.files if request.diff and f.path in request.diff]
    others = [f for f in request.files if f not in changed]
    for file in changed + others:
        sections.append(f"## File: {file.path}\n```\n{_numbered(file.content)}\n```")

    rendered, used = [], 0
    for section in sections:
        if used + len(section) > max_chars:
            first_line = section.splitlines()[0]
            rendered.append(f"{first_line}\n(omitted: over the context budget)")
            continue
        rendered.append(section)
        used += len(section)
    return "\n\n".join(rendered)
