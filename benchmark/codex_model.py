"""Use a signed-in Codex CLI as the model for the offline benchmark's ADK agents."""

import asyncio
import json
import os
from collections.abc import AsyncGenerator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field

from .comparison import InvalidReviewOutput

_VALIDATOR_TOOLS = {"run_test", "run_benchmark_test", "static_analysis", "mark_not_testable"}
_CLI_ENVIRONMENT = {
    "APPDATA", "CODEX_HOME", "COMSPEC", "HOME", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA",
    "PATH", "PATHEXT", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "WINDIR",
}


class _ValidatorCheck(BaseModel):
    description: str
    test_code: str


_validator_check: ContextVar[_ValidatorCheck | None] = ContextVar("benchmark_validator_check", default=None)


@contextmanager
def benchmark_validator_check(description: str, test_code: str) -> Iterator[None]:
    """Make a repository-owned check available to a single benchmark review."""
    token = _validator_check.set(_ValidatorCheck(description=description, test_code=test_code))
    try:
        yield
    finally:
        _validator_check.reset(token)


class _TextReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


class _FindingArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finding_id: str


class _UntestableArguments(_FindingArguments):
    reason: str


class _TestCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["run_test"]
    arguments: _FindingArguments


class _BenchmarkTestCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["run_benchmark_test"]
    arguments: _FindingArguments


class _StaticAnalysisCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["static_analysis"]
    arguments: _FindingArguments


class _UntestableCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["mark_not_testable"]
    arguments: _UntestableArguments


class _StaticValidatorReply(_TextReply):
    calls: list[_StaticAnalysisCall | _UntestableCall] = Field(max_length=1)


class _BenchmarkValidatorReply(_TextReply):
    calls: list[_BenchmarkTestCall | _StaticAnalysisCall | _UntestableCall] = Field(max_length=1)


class _ExecutableValidatorReply(_TextReply):
    calls: list[_TestCall | _StaticAnalysisCall | _UntestableCall] = Field(max_length=1)


def _strict_schema(schema: dict) -> dict:
    schema.pop("default", None)
    for key in ("properties", "$defs"):
        for member in schema.get(key, {}).values():
            _strict_schema(member)
    if "items" in schema:
        _strict_schema(schema["items"])
    for variant in schema.get("anyOf", []):
        _strict_schema(variant)
    if schema.get("type") == "object":
        schema["additionalProperties"] = False
        schema["required"] = list(schema.get("properties", {}))
    return schema


def _read_usage(events: bytes) -> types.GenerateContentResponseUsageMetadata | None:
    # Each invocation starts a fresh Codex thread. The terminal event holds its totals.
    for line in reversed(events.splitlines()):
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(event, dict) or event.get("type") != "turn.completed":
            continue
        usage = event.get("usage")
        if isinstance(usage, dict):
            input_tokens = usage.get("input_tokens")
            output_tokens = usage.get("output_tokens")
            if type(input_tokens) is int and type(output_tokens) is int and min(input_tokens, output_tokens) >= 0:
                return types.GenerateContentResponseUsageMetadata(
                    prompt_token_count=input_tokens,
                    candidates_token_count=output_tokens,
                    total_token_count=input_tokens + output_tokens,
                )
        return None
    return None


class CodexLlm(BaseLlm):
    model: str = "gpt-6.1-terra"
    reasoning_effort: str = "medium"
    timeout_seconds: float = Field(default=90, gt=0)

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        schema = llm_request.config.response_schema
        tool_names = set(llm_request.tools_dict)
        if schema is not None and (not isinstance(schema, type) or not issubclass(schema, BaseModel) or tool_names):
            raise ValueError("Structured Codex responses require a Pydantic model and no ADK tools.")
        if not tool_names <= _VALIDATOR_TOOLS:
            raise ValueError("This adapter only supports the benchmark's validator tools.")

        check = _validator_check.get()
        if check is None:
            tool_names.discard("run_test")
        declarations = [
            declaration.model_dump(mode="json", exclude_none=True)
            for tool in llm_request.config.tools or []
            for declaration in tool.function_declarations or []
            if declaration.name in tool_names
        ]
        if tool_names != {declaration["name"] for declaration in declarations}:
            raise ValueError("Missing a validator tool declaration.")
        request = {
            **llm_request.config.model_dump(mode="json", include={"system_instruction"}, exclude_none=True),
            "messages": [content.model_dump(mode="json", exclude_none=True) for content in llm_request.contents],
            "tools": declarations,
        }
        prompt = "Complete the following Google ADK step using its instructions and message history. Use no Codex tools.\n"
        if tool_names:
            prompt += (
                "Request an ADK tool by placing one call in `calls` and setting `text` to an empty string. "
                "Use only a declared tool. On completion, leave `calls` empty and give the result in `text`.\n"
            )
        if "run_test" in tool_names:
            assert check is not None
            test_declaration = next(declaration for declaration in declarations if declaration["name"] == "run_test")
            test_declaration.clear()
            test_declaration.update(
                name="run_test",
                description="Run the supplied benchmark check for the specified finding.",
                parameters=_strict_schema(_FindingArguments.model_json_schema()),
            )
            prompt += (
                "Use run_test only for a finding that the supplied benchmark check can verify. "
                "Provide the finding ID. The adapter supplies the script. Use the static tools for other findings.\n"
            )
            request["benchmark_check"] = check.model_dump()
        prompt += json.dumps(request, ensure_ascii=False)
        reply_model: type[BaseModel] = _TextReply
        if "run_test" in tool_names:
            reply_model = _ExecutableValidatorReply
        elif "run_benchmark_test" in tool_names:
            reply_model = _BenchmarkValidatorReply
        elif tool_names:
            reply_model = _StaticValidatorReply
        response_model = schema or reply_model
        text, usage = await self._run_codex(prompt, _strict_schema(response_model.model_json_schema()))
        reply = response_model.model_validate_json(text)
        if schema is not None:
            part = types.Part(text=reply.model_dump_json())
        elif isinstance(reply, (_StaticValidatorReply, _BenchmarkValidatorReply, _ExecutableValidatorReply)) and reply.calls:
            call = reply.calls[0]
            if reply.text.strip() or call.name not in tool_names:
                raise InvalidReviewOutput("Invalid ADK tool reply from Codex.")
            arguments = call.arguments.model_dump()
            if isinstance(call, _TestCall):
                assert check is not None
                arguments["test_code"] = check.test_code
            part = types.Part.from_function_call(name=call.name, args=arguments)
        elif reply.text.strip():
            part = types.Part(text=reply.text)
        else:
            raise InvalidReviewOutput("Codex returned an empty ADK reply.")
        yield LlmResponse(content=types.Content(role="model", parts=[part]), usage_metadata=usage)

    async def _run_codex(
        self, prompt: str, schema: dict,
    ) -> tuple[str, types.GenerateContentResponseUsageMetadata | None]:
        environment = {key: value for key, value in os.environ.items() if key.upper() in _CLI_ENVIRONMENT}
        with TemporaryDirectory(prefix="benchmark-codex-") as temp:
            directory = Path(temp)
            schema_path = directory / "schema.json"
            result_path = directory / "result.json"
            schema_path.write_text(json.dumps(schema), encoding="utf-8")
            command = [
                "codex", "exec", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
                "--ephemeral", "--sandbox", "read-only", "--disable", "shell_tool", "--disable", "unified_exec",
                "--model", self.model, "-c", f"model_reasoning_effort={json.dumps(self.reasoning_effort)}",
                "--json", "--output-schema", str(schema_path), "--output-last-message", str(result_path), "-",
            ]
            try:
                process = await asyncio.create_subprocess_exec(
                    *command, cwd=directory, env=environment,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                )
            except OSError as error:
                raise RuntimeError("Could not start the Codex CLI.") from error
            try:
                events, _ = await asyncio.wait_for(process.communicate(prompt.encode("utf-8")), self.timeout_seconds)
            except (TimeoutError, asyncio.CancelledError):
                if process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    await process.wait()
                raise
            if process.returncode:
                raise RuntimeError(f"Codex {self.model} exited with code {process.returncode}.")
            if not result_path.is_file():
                raise InvalidReviewOutput("Codex did not return a structured response.")
            return result_path.read_text(encoding="utf-8"), _read_usage(events)
