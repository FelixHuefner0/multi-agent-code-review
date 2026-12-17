"""Opt-in end-to-end checks for the model selected in .env (pytest -m llm)."""

import json

import pytest

from code_review.agent import root_agent
from code_review.agents.validator import STATIC_VALIDATION_INSTRUCTION, STATIC_VALIDATION_TOOLS
from code_review.runner import review
from code_review.schemas import CodeReview, ReviewRequest

pytestmark = [pytest.mark.llm, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def no_real_llm(monkeypatch):
    """Override the offline fixture only for this opt-in module, using static validation."""
    validator = next(node for node in root_agent.graph.nodes if node.name == "validator")
    monkeypatch.setattr(validator, "instruction", STATIC_VALIDATION_INSTRUCTION)
    monkeypatch.setattr(validator, "tools", STATIC_VALIDATION_TOOLS)
    monkeypatch.setenv("REVIEW_REPORT_METRICS", "1")


@pytest.mark.parametrize("expression", ["price * quantity", "price"], ids=["clean", "correctness-bug"])
async def test_live_review_returns_a_structured_result_and_metrics(expression, capsys):
    request = ReviewRequest(files=[{
        "path": "pricing.py",
        "content": f'def total(price: int, quantity: int) -> int:\n    """Return the total price."""\n    return {expression}\n',
    }])

    result = await review(request)

    assert CodeReview.model_validate_json(result.model_dump_json()) == result
    assert result.summary.strip()
    report, = [json.loads(line) for line in capsys.readouterr().err.splitlines() if '"review_metrics"' in line]
    assert report["status"] == "ok"
    assert report["latency_ms"] > 0
    assert report["model_calls"] >= 3
    assert 0 <= report["usage_reported_calls"] <= report["model_calls"]
    if report["usage_reported_calls"]:
        assert report["input_tokens"] > 0
        assert report["output_tokens"] > 0
        assert report["total_tokens"] >= report["input_tokens"]
