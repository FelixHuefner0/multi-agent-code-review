import asyncio
import json
from pathlib import Path

import pytest
from google.adk.models.llm_request import LlmRequest
from google.adk.tools import FunctionTool
from google.genai import types
from pydantic import ValidationError

from benchmark.codex_model import CodexLlm, _read_usage, benchmark_validator_check
from benchmark.comparison import InvalidReviewOutput
from code_review.agent import root_agent
from code_review.runner import review
from code_review.schemas import FindingList, ReviewRequest, SupervisorDecision
from code_review.tools import validation_tools
from code_review.tools.sandbox import SandboxResult
from code_review.tools.validation_tools import mark_not_testable, run_test, static_analysis
from observability.plugin import capture_metrics

MEAN_TEST = "from mean import mean\nassert mean([2, 4]) == 3"


@pytest.fixture
def codex_reply(monkeypatch):
    calls = []

    def script(reply):
        async def run(_model, prompt, schema):
            calls.append((json.loads(prompt.rsplit("\n", 1)[-1]), schema))
            return json.dumps(reply), None

        monkeypatch.setattr(CodexLlm, "_run_codex", run)
        return calls

    return script


async def response_part(request):
    responses = [response async for response in CodexLlm().generate_content_async(request)]
    return responses[0].content.parts[0]


def validator_request(*functions):
    request = LlmRequest(
        contents=[types.Content(role="user", parts=[types.Part(text="Finding F1: mean divides by too much.")])],
        config=types.GenerateContentConfig(system_instruction="Verify arithmetic only."),
    )
    request.append_tools([FunctionTool(function) for function in functions])
    return request


@pytest.mark.asyncio
async def test_planner_receives_adk_context_and_returns_text(codex_reply):
    calls = codex_reply({"text": "Check the divisor."})
    request = LlmRequest(
        contents=[types.Content(role="user", parts=[types.Part(text="Review the mean function.")])],
        config=types.GenerateContentConfig(system_instruction="Plan the review."),
    )

    part = await response_part(request)

    assert part.text == "Check the divisor."
    payload, schema = calls[0]
    assert payload["system_instruction"] == "Plan the review."
    assert payload["messages"] == [{"role": "user", "parts": [{"text": "Review the mean function."}]}]
    assert payload["tools"] == []
    assert schema["required"] == ["text"]


@pytest.mark.asyncio
async def test_requests_the_prepared_benchmark_check_by_finding_id(codex_reply):
    def run_benchmark_test(finding_id: str) -> dict:
        return {"finding_id": finding_id}

    arguments = {"finding_id": "F1"}
    calls = codex_reply({"text": "", "calls": [{"name": "run_benchmark_test", "arguments": arguments}]})

    part = await response_part(validator_request(run_benchmark_test, mark_not_testable))

    assert part.function_call.name == "run_benchmark_test"
    assert part.function_call.args == arguments
    _, schema = calls[0]
    assert "_TestCall" not in schema["$defs"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("output_schema", "reply"),
    [
        (FindingList, {"findings": []}),
        (SupervisorDecision, {"summary": "The mean is correct.", "recommendation": "approve", "keep_unverified": []}),
    ],
)
async def test_structured_responses_use_strict_schema(codex_reply, output_schema, reply):
    calls = codex_reply(reply)
    request = LlmRequest(config=types.GenerateContentConfig(response_schema=output_schema))

    assert json.loads((await response_part(request)).text) == reply
    _, schema = calls[0]
    for object_schema in (schema, *schema.get("$defs", {}).values()):
        assert object_schema["additionalProperties"] is False
        assert set(object_schema["required"]) == object_schema["properties"].keys()
        assert all("default" not in field for field in object_schema["properties"].values())


@pytest.mark.asyncio
async def test_forwards_validator_arguments_and_history(codex_reply):
    arguments = {"finding_id": "F1"}
    calls = codex_reply({"text": "", "calls": [{"name": "run_test", "arguments": arguments}]})
    request = validator_request(run_test, mark_not_testable)
    request.contents.append(
        types.Content(role="user", parts=[types.Part.from_function_response(name="run_test", response={"verdict": "refuted"})])
    )

    with benchmark_validator_check("Check the mean of two numbers.", MEAN_TEST):
        part = await response_part(request)

    assert part.function_call.name == "run_test"
    assert part.function_call.args == {**arguments, "test_code": MEAN_TEST}
    payload, _ = calls[0]
    assert [tool["name"] for tool in payload["tools"]] == ["run_test", "mark_not_testable"]
    assert payload["tools"][0]["parameters"]["required"] == ["finding_id"]
    assert payload["benchmark_check"]["test_code"] == MEAN_TEST
    assert payload["messages"][-1]["parts"][0]["function_response"]["response"] == {"verdict": "refuted"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("static_analysis", {"finding_id": "F1"}),
        ("mark_not_testable", {"finding_id": "F1", "reason": "The check concerns a design choice."}),
    ],
)
async def test_forwards_static_tools_without_an_approved_check(codex_reply, name, arguments):
    calls = codex_reply({"text": "", "calls": [{"name": name, "arguments": arguments}]})

    part = await response_part(validator_request(run_test, static_analysis, mark_not_testable))

    assert part.function_call.name == name
    assert part.function_call.args == arguments
    payload, schema = calls[0]
    assert [tool["name"] for tool in payload["tools"]] == ["static_analysis", "mark_not_testable"]
    assert "benchmark_check" not in payload
    assert "_TestCall" not in schema["$defs"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arguments",
    [
        {"check": {"finding_id": "F1", "test_code": MEAN_TEST}},
        {"finding_id": "F1", "test_code": "assert 2 + 2 == 4"},
    ],
)
async def test_rejects_legacy_arguments_and_unapproved_test_code(codex_reply, arguments):
    codex_reply({"text": "", "calls": [{"name": "run_test", "arguments": arguments}]})

    with benchmark_validator_check("Check the mean of two numbers.", MEAN_TEST), pytest.raises(ValidationError):
        await response_part(validator_request(run_test, static_analysis))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "error"),
    [
        ({"text": "", "calls": [{"name": "run_test", "arguments": {
            "finding_id": "F1",
        }}]}, ValidationError),
        ({"text": "", "calls": [{"name": "static_analysis", "arguments": {"finding_id": "F1"}}]}, InvalidReviewOutput),
        ({"text": "", "calls": [{"name": "unknown_tool", "arguments": {}}]}, ValidationError),
        ({"text": "Finished", "calls": [{"name": "mark_not_testable", "arguments": {
            "finding_id": "F1", "reason": "It describes a design choice."
        }}]}, InvalidReviewOutput),
        ({"text": "", "calls": []}, InvalidReviewOutput),
    ],
)
async def test_rejects_invalid_tool_responses(codex_reply, reply, error):
    codex_reply(reply)

    with pytest.raises(error):
        await response_part(validator_request(run_test, mark_not_testable))


@pytest.mark.asyncio
async def test_benchmark_adapter_runs_through_adk_tool_round_trip(monkeypatch):
    tested = {
        "id": "F1", "file": "mean.py", "line": 2, "category": "correctness", "severity": "high",
        "title": "Wrong divisor", "explanation": "Mean divides by too much.", "suggested_fix": "Use len(values).",
    }
    replies = iter([
        {"text": "Check the divisor on line 2."},
        {"findings": [tested]},
        {"text": "", "calls": [{"name": "run_test", "arguments": {"finding_id": "F1"}}]},
        {"text": "F1 confirmed", "calls": []},
        {"summary": "The test found a wrong divisor.", "recommendation": "request_changes", "keep_unverified": []},
    ])
    prompts = []

    async def scripted_codex(_model, prompt, _schema):
        prompts.append(json.loads(prompt.rsplit("\n", 1)[-1]))
        return json.dumps(next(replies)), types.GenerateContentResponseUsageMetadata(
            prompt_token_count=100, candidates_token_count=20, total_token_count=120
        )

    def fake_sandbox(files, test_code):
        assert [file.path for file in files] == ["mean.py"]
        assert test_code == MEAN_TEST
        return SandboxResult(exit_code=1, output="AssertionError")

    monkeypatch.setattr(CodexLlm, "_run_codex", scripted_codex)
    monkeypatch.setattr(validation_tools, "run_python", fake_sandbox)
    for node in root_agent.graph.nodes:
        if hasattr(node, "model"):
            monkeypatch.setattr(node, "model", CodexLlm())
    request = ReviewRequest(files=[{
        "path": "mean.py", "content": "def mean(values):\n    return sum(values) / (len(values) + 1)\n",
    }])

    with capture_metrics() as metrics, benchmark_validator_check("Check the mean of two numbers.", MEAN_TEST):
        result = await review(request)

    assert result.findings[0].verdict == "confirmed"
    assert prompts[3]["messages"][-1]["parts"][0]["function_response"]["response"]["verdict"] == "confirmed"
    assert len(prompts) == 5
    assert metrics["usage_reported_calls"] == metrics["model_calls"] == 5
    assert metrics["total_tokens"] == 600


@pytest.mark.asyncio
async def test_cli_uses_terra_medium_and_keeps_secrets_out(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret-for-test")
    monkeypatch.setenv("LLM_API_KEY", "other-secret-for-test")

    class Process:
        returncode = 0

        async def communicate(self, payload):
            assert payload == b"review arithmetic"
            events = (
                b'{"type":"item.completed"}\n'
                b'{"type":"turn.completed","usage":{"input_tokens":42,"cached_input_tokens":10,'
                b'"output_tokens":8,"reasoning_output_tokens":3}}\r\n'
            )
            return events, None

    async def create_process(*args, cwd, env, **_kwargs):
        assert args[:2] == ("codex", "exec")
        assert args[args.index("--model") + 1] == "gpt-6.1-terra"
        assert args[args.index("-c") + 1] == 'model_reasoning_effort="medium"'
        assert args[args.index("--sandbox") + 1] == "read-only"
        assert {"--ephemeral", "--ignore-user-config", "--json", "shell_tool", "unified_exec"} <= set(args)
        assert _kwargs["stdout"] == asyncio.subprocess.PIPE
        assert "OPENAI_API_KEY" not in env and "LLM_API_KEY" not in env
        assert Path(args[args.index("--output-schema") + 1]).parent == cwd
        Path(args[args.index("--output-last-message") + 1]).write_text('{"text": "done"}', encoding="utf-8")
        return Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_process)

    reply, usage = await CodexLlm()._run_codex("review arithmetic", {})
    assert reply == '{"text": "done"}'
    assert (usage.prompt_token_count, usage.candidates_token_count, usage.total_token_count) == (42, 8, 50)


@pytest.mark.parametrize("event", [
    b"invalid json\n",
    b'{"type":"turn.completed","usage":{"input_tokens":1}}\n',
    b'{"type":"turn.completed","usage":{"input_tokens":true,"output_tokens":3}}\n',
])
def test_missing_or_invalid_usage_is_unknown(event):
    assert _read_usage(event) is None


@pytest.mark.asyncio
async def test_timeout_stops_the_cli_process(monkeypatch):
    class Process:
        returncode = None

        async def communicate(self, _payload):
            await asyncio.Future()

        def kill(self):
            self.returncode = -1

        async def wait(self):
            return self.returncode

    process = Process()

    async def create_process(*_args, **_kwargs):
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_process)

    with pytest.raises(TimeoutError):
        await CodexLlm(timeout_seconds=0.01)._run_codex("review arithmetic", {})
    assert process.returncode == -1
