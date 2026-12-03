"""Shared data contracts between the agents, the benchmark and the CLI.

Agents never read each other's chat history. They exchange only these
objects through session state (context isolation, see docs/architecture.md).
Changing a model here changes the interface for the whole team.
"""

from typing import Literal

from pydantic import BaseModel, Field

Category = Literal["correctness", "security", "design"]
Severity = Literal["low", "medium", "high", "critical"]
Verdict = Literal["confirmed", "refuted", "not_testable", "inconclusive"]
Recommendation = Literal["approve", "request_changes"]


# ── Input ──────────────────────────────────────────────────────────────────────


class SourceFile(BaseModel):
    path: str = Field(description="Path relative to the repository root, e.g. 'src/app.py'")
    content: str


class ReviewRequest(BaseModel):
    """What gets reviewed: the files (after the change) and, optionally, the diff."""

    files: list[SourceFile] = Field(min_length=1)
    diff: str | None = Field(default=None, description="Unified diff of the change, if any")
    description: str = Field(default="", description="PR description or task specification")


# ── Reviewer output (constrained decoding) ─────────────────────────────────────


class Finding(BaseModel):
    id: str = Field(description="Short unique id, e.g. 'F1'")
    file: str = Field(description="Path of the file that contains the issue")
    line: int = Field(ge=1, description="Line number where the issue is")
    category: Category
    severity: Severity
    title: str = Field(max_length=120, description="One-line summary of the issue")
    explanation: str = Field(description="Why this is a problem and when it happens")
    suggested_fix: str = Field(default="", description="How to fix it")


class FindingList(BaseModel):
    findings: list[Finding] = Field(max_length=15)


# ── Validator output (written by its tools) ────────────────────────────────────


class Validation(BaseModel):
    finding_id: str
    verdict: Verdict
    evidence: str = Field(description="Test output or reason, shortened")


class LedgerEntry(BaseModel):
    """One finding and what we currently know about it."""

    finding: Finding
    validation: Validation | None = None


# ── Supervisor output and final result ─────────────────────────────────────────


class SupervisorDecision(BaseModel):
    summary: str = Field(description="Three to five sentences for the author of the change")
    recommendation: Recommendation
    keep_unverified: list[str] = Field(
        default_factory=list,
        description="Ids of not_testable or inconclusive findings that are still worth reporting",
    )


class ReviewedFinding(Finding):
    verdict: Verdict
    evidence: str


class CodeReview(BaseModel):
    """The final result of one review run."""

    summary: str
    recommendation: Recommendation
    findings: list[ReviewedFinding]

    def to_markdown(self) -> str:
        lines = [f"## Code review: {self.recommendation}", "", self.summary, ""]
        for f in self.findings:
            lines.append(f"- **[{f.severity}] {f.title}** ({f.category}, {f.verdict}): `{f.file}:{f.line}`")
            lines.append(f"  {f.explanation}")
            if f.suggested_fix:
                lines.append(f"  Fix: {f.suggested_fix}")
        if not self.findings:
            lines.append("No issues found.")
        return "\n".join(lines)
