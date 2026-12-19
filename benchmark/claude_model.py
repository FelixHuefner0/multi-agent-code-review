"""Run the benchmark's structured ADK steps through Claude Code."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from google.genai import types

from .codex_model import _CLI_ENVIRONMENT, CodexLlm
from .comparison import InvalidReviewOutput


class ClaudeLlm(CodexLlm):
    model: str = "claude-sonnet-5-5"
    reasoning_effort: str = "low"

    async def _run_codex(
        self, prompt: str, schema: dict,
    ) -> tuple[str, types.GenerateContentResponseUsageMetadata | None]:
        environment = {key: value for key, value in os.environ.items() if key.upper() in _CLI_ENVIRONMENT}
        environment.update(DISABLE_TELEMETRY="1", DISABLE_ERROR_REPORTING="1")
        with TemporaryDirectory(prefix="benchmark-claude-") as temp:
            directory = Path(temp)
            settings = directory / "settings.json"
            settings.write_text(json.dumps({"disableAllHooks": True}), encoding="utf-8")
            mcp = directory / "mcp.json"
            mcp.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
            try:
                process = await asyncio.create_subprocess_exec(
                    "claude", "--print", "--model", self.model, "--effort", self.reasoning_effort,
                    "--output-format", "json", "--json-schema", json.dumps(schema),
                    "--tools", "", "--no-session-persistence", "--strict-mcp-config", "--mcp-config", str(mcp),
                    "--setting-sources", "", "--settings", str(settings), "--disable-slash-commands",
                    cwd=directory, env=environment,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
            except OSError as error:
                raise RuntimeError("Could not start the Claude CLI.") from error
            try:
                output, error = await asyncio.wait_for(process.communicate(prompt.encode("utf-8")), self.timeout_seconds)
            except (TimeoutError, asyncio.CancelledError):
                if process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    await process.wait()
                raise

        try:
            response = json.loads(output)
        except (json.JSONDecodeError, UnicodeDecodeError):
            response = {}
        if isinstance(response, list):
            response = next((event for event in reversed(response) if event.get("type") == "result"), {})
        if process.returncode or response.get("is_error"):
            message = " ".join((str(response.get("result", "")), str(response.get("errors", "")),
                                error.decode("utf-8", errors="replace"))).casefold()
            categories = {
                "authentication": ("please run /login", "not logged in", "authentication", "unauthorized"),
                "model_unavailable": ("model not found", "invalid model", "do not have access"),
                "rate_limit": ("rate limit", "usage limit", "overloaded"),
                "configuration": ("invalid schema", "unknown option", "invalid argument"),
            }
            category = next((name for name, patterns in categories.items() if any(p in message for p in patterns)),
                            "unknown")
            raise RuntimeError(f"Claude Code exited with code {process.returncode}; category={category}.")
        shaped = response.get("structured_output")
        if shaped is None:
            raise InvalidReviewOutput("Claude Code returned no structured_output.")
        usage = None
        reported = response.get("usage")
        if isinstance(reported, dict):
            parts = (reported.get("input_tokens"), reported.get("cache_creation_input_tokens", 0),
                     reported.get("cache_read_input_tokens", 0), reported.get("output_tokens"))
            if all(type(value) is int and value >= 0 for value in parts):
                input_tokens = sum(parts[:3])
                usage = types.GenerateContentResponseUsageMetadata(
                    prompt_token_count=input_tokens, candidates_token_count=parts[3], total_token_count=sum(parts),
                )
        return json.dumps(shaped, ensure_ascii=False), usage
