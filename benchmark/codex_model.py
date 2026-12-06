"""Use a signed-in Codex CLI as the model for the offline benchmark's ADK agents."""

import asyncio
import json
import os
from collections.abc import AsyncGenerator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field

from code_review.tools.validation_tools import BugCheck

from .comparison import InvalidReviewOutput

_VALIDATOR_TOOLS = {"run_test", "mark_not_testable"}
_CLI_ENVIRONMENT = {
    "APPDATA", "CODEX_HOME", "COMSPEC", "HOME", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA",
    "PATH", "PATHEXT", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "WINDIR",
}


class _TextReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


class _TestArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    check: BugCheck


class _UntestableArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finding_id: str
    reason: str


class _TestCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["run_test"]
    arguments: _TestArguments


class _UntestableCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["mark_not_testable"]
    arguments: _UntestableArguments


class _ValidatorReply(_TextReply):
    calls: list[_TestCall | _UntestableCall] = Field(max_length=1)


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
                "Use only a declared tool. For the supplied arithmetic code, test only its functional behavior "
                "with plain assertions. On completion, leave `calls` empty and give the result in `text`.\n"
            )
        prompt += json.dumps(request, ensure_ascii=False)
        response_model = schema or (_ValidatorReply if tool_names else _TextReply)
        reply = response_model.model_validate_json(
            await self._run_codex(prompt, _strict_schema(response_model.model_json_schema()))
        )
        if schema is not None:
            part = types.Part(text=reply.model_dump_json())
        elif isinstance(reply, _ValidatorReply) and reply.calls:
            call = reply.calls[0]
            if reply.text.strip() or call.name not in tool_names:
                raise InvalidReviewOutput("Invalid ADK tool reply from Codex.")
            part = types.Part.from_function_call(name=call.name, args=call.arguments.model_dump())
        elif reply.text.strip():
            part = types.Part(text=reply.text)
        else:
            raise InvalidReviewOutput("Codex returned an empty ADK reply.")
        yield LlmResponse(content=types.Content(role="model", parts=[part]))

    async def _run_codex(self, prompt: str, schema: dict) -> str:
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
                "--output-schema", str(schema_path), "--output-last-message", str(result_path), "-",
            ]
            try:
                process = await asyncio.create_subprocess_exec(
                    *command, cwd=directory, env=environment,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
            except OSError as error:
                raise RuntimeError("Could not start the Codex CLI.") from error
            try:
                await asyncio.wait_for(process.communicate(prompt.encode("utf-8")), self.timeout_seconds)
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
            return result_path.read_text(encoding="utf-8")
