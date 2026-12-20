import json
from os import environ
from types import SimpleNamespace

import pytest
from google.adk.models.lite_llm import LiteLLMClient
from google.genai import types

from benchmark import run_single_agent_holdout, run_workflow_benchmark
from benchmark.cases import load_case_pairs
from code_review.schemas import Finding, FindingList, ReviewRequest, SourceFile
from code_review.tools import validation_tools
from code_review.tools.sandbox import SandboxResult
from tests.conftest import ScriptedLlm, text, tool_call


def _scripted_model(name: str, tokens: int) -> ScriptedLlm:
    finding = {
        "id": "F1", "file": "closest_integer.py", "line": 12,
        "category": "correctness", "severity": "high", "title": "Rounds toward zero",
        "explanation": "It rounds half-integers toward zero.",
    }
    would_approve = {"summary": "No findings.", "recommendation": "approve", "keep_unverified": []}
    confirmed = {"summary": "The check failed.", "recommendation": "request_changes", "keep_unverified": []}
    turns = [
        text("Check rounding."), text({"findings": [finding]}),
        tool_call("run_benchmark_test", finding_id="F1"), text("F1 confirmed."), text(confirmed),
    ]
    for _ in range(5):
        turns.extend([text("Review the arithmetic."), text({"findings": []}), text(would_approve)])
    return ScriptedLlm(model=name, turns=turns, usage=types.GenerateContentResponseUsageMetadata(
        prompt_token_count=tokens - 1, candidates_token_count=1, total_token_count=tokens,
    ))


@pytest.mark.parametrize(("peer", "peer_name"), [("fh-lion", "fh_lion"), ("i7", "i7")])
def test_workflow_benchmark_compares_both_backends_with_shared_checks_and_usage(monkeypatch, peer, peer_name):
    fh = _scripted_model("fh-test", 10)
    scripted_codex = _scripted_model("codex-test", 20)
    sandbox_calls = []

    def fake_sandbox(files, test_code, *, wsl_distribution):
        sandbox_calls.append((files[0].path, test_code, wsl_distribution))
        return SandboxResult(exit_code=1, output="AssertionError")

    class FakeCodex(ScriptedLlm):
        reasoning_effort: str = "low"

    monkeypatch.setattr(run_workflow_benchmark, "_fh_lion_model", lambda: fh)
    monkeypatch.setattr(run_workflow_benchmark, "_i7_model", lambda: fh)
    monkeypatch.setattr(
        run_workflow_benchmark, "CodexLlm",
        lambda **_: FakeCodex(**scripted_codex.model_dump()),
    )
    monkeypatch.setattr(run_workflow_benchmark, "_benchmark_settings", lambda _: {})
    monkeypatch.setattr(run_workflow_benchmark, "_run_validator_test", fake_sandbox)

    report = run_workflow_benchmark.run("Ubuntu", codex_model="codex-test", codex_reasoning="low", peer=peer)

    assert len(report["runs"]) == 12
    assert report["coverage"]["common_complete_pairs"] == 3
    assert len(sandbox_calls) == 2 and sandbox_calls[0] == sandbox_calls[1]
    assert sandbox_calls[0][0] == "closest_integer.py"
    assert sandbox_calls[0][2] == "Ubuntu"
    call = next(request for request in fh.requests if "run_benchmark_test" in request.tools_dict)
    assert set(call.tools_dict) == {"run_benchmark_test", "mark_not_testable", "static_analysis"}
    report_summary = report["presentation"]
    assert report_summary["common_versions_with_complete_tokens"] == 6
    assert report_summary["profiles"][peer_name]["matched_faulty_targets"] == 1
    assert report_summary["profiles"]["codex"]["matched_faulty_targets"] == 1
    assert report_summary["profiles"][peer_name]["total_tokens"] == 200
    assert report_summary["profiles"]["codex"]["total_tokens"] == 400
    assert {row["recommendation"] for row in report["runs"]} == {"approve", "request_changes"}


@pytest.mark.asyncio
async def test_rounding_test_confirms_only_the_finding_it_exercises(monkeypatch):
    pairs = load_case_pairs(run_workflow_benchmark.DEVELOPMENT_MANIFEST)
    pair = next(pair for pair in pairs if pair.task_id == "Python/99")
    in_scope = {
        "id": "F1", "file": "closest_integer.py", "line": 12,
        "category": "correctness", "severity": "high", "title": "Half-integers round toward zero",
        "explanation": "The positive branch uses floor and the negative branch uses ceil.",
    }
    out_of_scope = {
        **in_scope, "id": "F2", "title": "Python's round function uses ties-to-even",
        "explanation": "It calls round(14.5), which returns 14 instead of 15.",
    }
    model = ScriptedLlm(model="rounding-test", turns=[
        text("Check the rounding rule."),
        text({"findings": [in_scope, out_of_scope]}),
        tool_call("run_benchmark_test", finding_id="F2"),
        tool_call("run_benchmark_test", finding_id="F1"),
        text("F1 is confirmed and F2 is untested."),
        text({"summary": "The rounding rule fails.", "recommendation": "request_changes", "keep_unverified": ["F2"]}),
    ])
    sandbox_calls = []

    def fake_sandbox(files, test_code, *, wsl_distribution):
        sandbox_calls.append(test_code)
        return SandboxResult(exit_code=1, output="AssertionError: Benchmark check failed.")

    monkeypatch.setattr(run_workflow_benchmark, "_run_validator_test", fake_sandbox)
    monkeypatch.setattr(validation_tools, "run_ruff", lambda files: [])
    checks = run_workflow_benchmark._fixture_checks(pairs)
    result = await run_workflow_benchmark._review_fixture(
        pair.faulty.request, model=model, checks=checks, wsl_distribution=None,
    )

    assert sandbox_calls == [checks[pair.faulty.request.model_dump_json()][1]]
    findings = {finding.id: finding for finding in result.findings}
    assert findings["F1"].verdict == "confirmed"
    assert findings["F2"].verdict == "not_testable"
    assert "does not exercise this finding" in findings["F2"].evidence


@pytest.mark.parametrize(("pair_id", "file", "line", "covered", "uncovered"), [
    ("humanevalfix-python-99", "closest_integer.py", 12, "Half-integers round toward zero",
     "Scientific notation bypasses half-integer handling"),
    ("humanevalfix-python-123", "get_odd_collatz.py", 10, "The odd step uses n * 2 + 1",
     "The even step should use integer division"),
    ("humanevalfix-python-103", "rounded_avg.py", 7, "The divisor is m - n",
     "The divisor is m - n, causing division by zero when n equals m"),
])
def test_prepared_check_requires_a_covered_claim(pair_id, file, line, covered, uncovered):
    scope = run_workflow_benchmark._CHECK_SCOPES[pair_id]
    finding = Finding(id="F1", file=file, line=line, category="correctness", severity="high",
                      title=covered, explanation="")

    assert scope.covers(finding)
    assert not scope.covers(finding.model_copy(update={"title": uncovered}))
    assert not scope.covers(finding.model_copy(update={"file": "other.py"}))


def test_i7_profile_uses_tunnel_without_the_configured_fh_key(monkeypatch):
    observed = {}

    def fake_get_model(role):
        assert role == "reviewer"
        for field in ("MODEL", "API_BASE", "API_KEY"):
            observed[field] = environ[f"REVIEWER_{field}"]
        return "mock-model"

    monkeypatch.setenv("LLM_API_KEY", "fh-key")
    monkeypatch.setenv("REVIEWER_API_KEY", "fh-role-key")
    monkeypatch.setattr(run_workflow_benchmark, "get_model", fake_get_model)

    assert run_workflow_benchmark._i7_model() == "mock-model"
    assert observed == {
        "MODEL": "openai/Qwen3-14B-Q4_K_M-64K",
        "API_BASE": "http://127.0.0.1:18080/v1",
        "API_KEY": "i7-local-benchmark",
    }
    assert environ["REVIEWER_API_KEY"] == "fh-role-key"


@pytest.mark.asyncio
@pytest.mark.parametrize(("profile", "model_id"), [
    ("qwen", "Qwen3-14B-Q4_K_M-64K"),
    ("qwen-9b", "Qwen3.5-9B-Q8_0"),
])
async def test_single_agent_qwen_uses_i7_with_thinking_disabled(monkeypatch, tmp_path, profile, model_id):
    pair = run_single_agent_holdout.load_holdout_pairs()[0]
    model = SimpleNamespace(model=f"openai/{model_id}", llm_client=None)
    requests = []

    def fake_i7(selected_id):
        assert selected_id == model_id
        return model

    async def fake_completion(self, **kwargs):
        requests.append(kwargs)

    async def fake_review(request, *, model, check):
        assert check is not None
        await model.llm_client.acompletion(model=model.model, extra_body={"keep": True})
        return FindingList(findings=[])

    monkeypatch.setattr(run_single_agent_holdout, "load_holdout_pairs", lambda: [pair])
    monkeypatch.setattr(run_single_agent_holdout, "_i7_model", fake_i7)
    monkeypatch.setattr(run_single_agent_holdout, "review_single_agent", fake_review)
    monkeypatch.setattr(LiteLLMClient, "acompletion", fake_completion)
    output = tmp_path / "qwen.json"

    await run_single_agent_holdout.run_shard(profile, 0, 1, output, 900, False, "test-head")

    report = json.loads(output.read_bytes())
    assert [row["status"] for row in report["runs"]] == ["success", "success"]
    assert report["settings"]["model"] == model.model
    assert report["settings"]["reasoning_effort"] == "none"
    assert requests == [{
        "model": model.model, "timeout": 900,
        "extra_body": {"keep": True, "chat_template_kwargs": {"enable_thinking": False},
                       "reasoning_budget_tokens": 0, "reasoning_budget_message": ""},
    }] * 2


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["```json\n", "Here are the findings.\n```json\n", "```json\nReview summary.\n"])
async def test_single_agent_accepts_fenced_finding_array(prefix):
    finding = Finding(id="F1", file="sample.py", line=1, category="correctness", severity="low",
                      title="Always returns zero", explanation="The task requires the original value.")
    request = ReviewRequest(files=[SourceFile(path="sample.py", content="def value(n): return 0\n")])
    reply = prefix + json.dumps([finding.model_dump()]) + "\n```"
    model = ScriptedLlm(model="qwen-test", turns=[text(reply)])

    result = await run_single_agent_holdout.review_single_agent(request, model=model, check=None)

    assert result.findings == [finding]


@pytest.mark.asyncio
async def test_single_agent_qwen_9b_consumes_tools_once(monkeypatch):
    request = ReviewRequest(files=[SourceFile(path="sample.py", content="def value(n): return n\n")])
    model = ScriptedLlm(model="openai/Qwen3.5-9B-Q8_0", turns=[
        tool_call("static_analysis", finding_id="F1"), text({"findings": []}),
    ])
    monkeypatch.setattr(run_single_agent_holdout, "run_ruff", lambda files: [])

    result = await run_single_agent_holdout.review_single_agent(request, model=model, check=None)

    assert result.findings == []
    assert set(model.requests[0].tools_dict) == {"static_analysis"}
    assert not model.requests[1].tools_dict
    assert model.requests[1].config.response_schema is FindingList


def test_missing_usage_is_excluded_for_both_backends():
    def row(variant, total, reports):
        return {
            "variant": variant, "pair_id": "pair", "arm": "faulty", "status": "success",
            "latency_seconds": 1.0, "matched_reference_findings": 1,
            "metrics": {"model_calls": 2, "usage_reported_calls": reports, "total_tokens": total},
        }

    result = run_workflow_benchmark._presentation_summary({
        "settings": {"profiles": {"fh_lion": {}, "codex": {}}},
        "runs": [row("fh_lion", 42, 2), row("codex", 10, 1)],
    })

    assert result["common_faulty_versions"] == 1
    assert result["common_versions_with_complete_tokens"] == 0
    assert result["profiles"]["fh_lion"]["total_tokens"] is None
    assert result["profiles"]["codex"]["total_tokens"] is None


def test_fh_profile_rejects_an_ollama_configuration(monkeypatch):
    monkeypatch.setenv("MODEL", "ollama_chat/qwen3:14b")
    monkeypatch.setenv("LLM_API_BASE", "http://localhost:11434")
    with pytest.raises(ValueError, match="FH Lion MODEL"):
        run_workflow_benchmark._fh_lion_model()
