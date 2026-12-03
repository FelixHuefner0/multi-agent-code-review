"""End-to-end wiring of the workflow with scripted models (no LLM, no Docker)."""

import pytest

from code_review.agents.reviewer import rebuttal, reviewer
from code_review.agents.supervisor import decider, planner
from code_review.agents.validator import validator
from code_review.runner import review
from code_review.schemas import ReviewRequest
from code_review.tools import validation_tools
from code_review.tools.sandbox import SandboxResult
from tests.conftest import text, tool_call

CODE = "def mean(xs):\n    return sum(xs) / len(xs) - 1\n"
REQUEST = ReviewRequest(files=[{"path": "stats.py", "content": CODE}])


def finding(finding_id: str, title: str) -> dict:
    return {"id": finding_id, "file": "stats.py", "line": 2, "category": "correctness",
            "severity": "high", "title": title, "explanation": "...", "suggested_fix": ""}


def check(finding_id: str, test_code: str):
    return tool_call("run_test", check={"finding_id": finding_id, "test_code": test_code})


@pytest.fixture
def fake_sandbox(monkeypatch):
    """Tests containing 'FAILS' fail, everything else passes."""
    def run(files, test_code):
        return SandboxResult(exit_code=1 if "FAILS" in test_code else 0, output="AssertionError")
    monkeypatch.setattr(validation_tools, "run_python", run)


@pytest.mark.asyncio
async def test_confirmed_kept_refuted_dropped_after_one_rebuttal(script, fake_sandbox):
    script(planner, [text("Look at line 2.")])
    script(reviewer, [text({"findings": [finding("F1", "Off by one"), finding("F2", "Empty list crash")]})])
    validator_llm = script(validator, [
        check("F1", "FAILS"), check("F2", "passes"), text("F1 confirmed, F2 refuted"),
        check("F2", "passes"), text("F2 refuted"),
    ])
    rebuttal_llm = script(rebuttal, [text({"findings": [finding("F2", "Empty list crash, restated")]})])
    script(decider, [text({"summary": "One bug.", "recommendation": "request_changes", "keep_unverified": []})])

    result = await review(REQUEST)

    assert [f.id for f in result.findings] == ["F1"]
    assert result.findings[0].verdict == "confirmed"
    assert result.recommendation == "request_changes"
    assert len(rebuttal_llm.requests) == 1          # exactly one debate round
    assert validator_llm.turns == []                # F2 was re-validated once


@pytest.mark.asyncio
async def test_no_findings_skips_validator(script):
    script(planner, [text("Nothing risky.")])
    script(reviewer, [text({"findings": []})])
    validator_llm = script(validator, [])
    script(decider, [text({"summary": "Looks good.", "recommendation": "approve", "keep_unverified": []})])

    result = await review(REQUEST)

    assert result.findings == []
    assert validator_llm.requests == []


@pytest.mark.asyncio
async def test_agents_only_see_their_instruction_and_input(script):
    """Context isolation: the reviewer gets the plan as input, not the planner's conversation."""
    script(planner, [text("PLAN-TEXT")])
    reviewer_llm = script(reviewer, [text({"findings": []})])
    script(decider, [text({"summary": "ok", "recommendation": "approve", "keep_unverified": []})])

    await review(REQUEST)

    request = reviewer_llm.requests[0]
    assert "return sum(xs)" in request.config.system_instruction      # code via {code_context}
    assert [c.parts[0].text for c in request.contents] == ["PLAN-TEXT"]
