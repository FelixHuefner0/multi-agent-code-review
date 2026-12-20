"""End-to-end wiring of the workflow with scripted models (no LLM, no Docker)."""

from pathlib import Path

import pytest

from code_review.agents.reviewer import rebuttal, reviewer
from code_review.agents.supervisor import decider, planner
from code_review.agents.validator import validator
from code_review.runner import review
from code_review.schemas import ReviewRequest
from code_review.tools import validation_tools
from code_review.tools.sandbox import SandboxResult
from observability.plugin import capture_metrics
from tests.conftest import text, tool_call

CODE = "def mean(xs):\n    return sum(xs) / len(xs) - 1\n"
REQUEST = ReviewRequest(files=[{"path": "stats.py", "content": CODE}])


def finding(finding_id: str, title: str) -> dict:
    return {"id": finding_id, "file": "stats.py", "line": 2, "category": "correctness",
            "severity": "high", "title": title, "explanation": "...", "suggested_fix": ""}


def check(finding_id: str, test_code: str):
    return tool_call("run_test", finding_id=finding_id, test_code=test_code)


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

    with capture_metrics() as metrics:
        result = await review(REQUEST)

    names = [step["name"] for step in metrics["steps"]]
    assert names.count("validator") == 2
    assert names.count("reviewer_rebuttal") == 1
    assert metrics["estimated_cost_usd"] is None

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


@pytest.mark.asyncio
async def test_static_analysis_evidence_reaches_the_review(script):
    """An untestable finding: the validator checks it with static_analysis and marks it
    not_testable, and the ruff evidence ends up in the final review. The reason does not
    mention ruff, so the evidence can only come from the tool. Runs the real tools
    (ruff needs no Docker), only the models are scripted."""
    discount = (Path(__file__).parent.parent / "examples" / "discount.py").read_text(encoding="utf-8")
    request = ReviewRequest(files=[{"path": "discount.py", "content": discount}])
    sql = {"id": "F1", "file": "discount.py", "line": 15, "category": "security", "severity": "high",
           "title": "SQL injection", "explanation": "name is put into the query", "suggested_fix": ""}
    reason = "Needs a database."

    script(planner, [text("Look at the query in find_customer.")])
    script(reviewer, [text({"findings": [sql]})])
    validator_llm = script(validator, [
        tool_call("static_analysis", finding_id="F1"),
        tool_call("mark_not_testable", finding_id="F1", reason=reason),
        text("F1 not_testable"),
    ])
    script(decider, [text({"summary": "SQL injection.", "recommendation": "request_changes",
                           "keep_unverified": ["F1"]})])

    result = await review(request)

    assert [f.id for f in result.findings] == ["F1"]
    assert result.findings[0].verdict == "not_testable"
    assert result.findings[0].evidence.startswith("Needs a database. | ruff: S608 at line 15")
    # The model's second turn saw the real tool result: ADK ran static_analysis on discount.py.
    tool_results = [part.function_response for content in validator_llm.requests[1].contents
                    for part in content.parts if part.function_response]
    assert tool_results[0].name == "static_analysis"
    assert tool_results[0].response["issues"][0]["code"] == "S608"


@pytest.mark.asyncio
async def test_repeating_validator_is_stopped(script, fake_sandbox):
    """A model that repeats run_test forever must not block the review."""
    script(planner, [text("Look at line 2.")])
    script(reviewer, [text({"findings": [finding("F1", "Off by one")]})])
    validator_llm = script(validator, [check("F1", "FAILS") for _ in range(50)])
    script(decider, [text({"summary": "One bug.", "recommendation": "request_changes", "keep_unverified": []})])

    result = await review(REQUEST)

    assert len(validator_llm.requests) == validation_tools.MAX_TEST_CALLS + 2
    assert [f.verdict for f in result.findings] == ["confirmed"]


@pytest.mark.asyncio
async def test_repeated_mark_not_testable_stops_without_changing_test_verdict(script, fake_sandbox):
    script(planner, [text("Check the average.")])
    script(reviewer, [text({"findings": [finding("F1", "Wrong average")]})])
    repeated = [tool_call("mark_not_testable", finding_id="F1", reason="The test passed.") for _ in range(37)]
    validator_llm = script(validator, [check("F1", "passes"), *repeated])
    script(rebuttal, [text({"findings": []})])
    decider_llm = script(decider, [text({"summary": "The test passed.", "recommendation": "approve",
                                        "keep_unverified": ["F1"]})])

    result = await review(REQUEST)

    assert len(validator_llm.requests) == 3
    tool_results = [part.function_response for content in validator_llm.requests[-1].contents
                    for part in content.parts if part.function_response]
    assert tool_results[-1].response["verdict"] == "refuted"
    assert '"verdict": "refuted"' in decider_llm.requests[0].contents[0].parts[0].text
    assert result.findings == []


@pytest.mark.asyncio
async def test_validator_round_tool_budget_covers_static_analysis(script, monkeypatch):
    static_calls = []

    def fake_ruff(files):
        static_calls.append(files)
        return []

    monkeypatch.setattr(validation_tools, "run_ruff", fake_ruff)
    script(planner, [text("Check the average.")])
    script(reviewer, [text({"findings": [finding("F1", "Wrong average")]})])
    validator_llm = script(validator, [tool_call("static_analysis", finding_id="F1") for _ in range(50)])
    script(rebuttal, [text({"findings": []})])
    script(decider, [text({"summary": "No test completed.", "recommendation": "approve",
                           "keep_unverified": ["F1"]})])

    result = await review(REQUEST)

    assert len(static_calls) == validation_tools.MAX_TOOL_CALLS_PER_FINDING
    assert len(validator_llm.requests) == validation_tools.MAX_TOOL_CALLS_PER_FINDING + 1
    assert [f.verdict for f in result.findings] == ["inconclusive"]
