"""ADK callbacks for review, model and tool timings without payload capture."""

import json
import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from time import perf_counter

from google.adk.plugins.base_plugin import BasePlugin
from opentelemetry.context import Context
from opentelemetry.trace import Span, StatusCode, set_span_in_context

from .tracing import get_tracer

TOKEN_ATTRIBUTES = {
    "input": "gen_ai.usage.input_tokens",
    "output": "gen_ai.usage.output_tokens",
    "total": "review.usage.total_tokens",
}


def _token_counts(usage) -> dict[str, int]:
    if usage is None:
        return {}
    input_tokens = usage.prompt_token_count
    output_tokens = usage.candidates_token_count
    total_tokens = usage.total_token_count
    if total_tokens is None and input_tokens is not None and output_tokens is not None:
        total_tokens = input_tokens + output_tokens
    return {key: value for key, value in (
        ("input", input_tokens), ("output", output_tokens), ("total", total_tokens)
    ) if value is not None}


@dataclass
class ReviewRun:
    span: Span
    report: bool
    started: float = field(default_factory=perf_counter)
    model_spans: dict[str, Span] = field(default_factory=dict)
    tool_spans: dict[tuple[str, str | None], Span] = field(default_factory=dict)
    tokens: Counter[str] = field(default_factory=Counter)
    usage_reported_calls: int = 0
    model_calls: int = 0
    failed: bool = False

    def child(self, name: str, kind: str, **attributes: str) -> Span:
        return get_tracer().start_span(
            name,
            context=set_span_in_context(self.span),
            attributes={"langfuse.observation.type": kind, **attributes},
        )

    def finish(self) -> None:
        for span in (*self.model_spans.values(), *self.tool_spans.values()):
            span.set_status(StatusCode.ERROR)
            span.end()
        self.span.set_status(StatusCode.ERROR if self.failed else StatusCode.OK)
        elapsed_ms = round((perf_counter() - self.started) * 1000, 3)
        tokens = {key: self.tokens.get(key, None if self.model_calls else 0) for key in TOKEN_ATTRIBUTES}
        metrics = {
            "latency_ms": elapsed_ms,
            "model_calls": self.model_calls,
            "usage_reported_calls": self.usage_reported_calls,
            **{f"{key}_tokens": value for key, value in tokens.items()},
        }
        self.span.set_attributes({f"review.{key}": value for key, value in metrics.items() if value is not None})
        self.span.end()
        if self.report:
            print(json.dumps({
                "event": "review_metrics",
                "trace_id": f"{self.span.get_span_context().trace_id:032x}",
                "status": "error" if self.failed else "ok",
                **metrics,
            }), file=sys.stderr)


class ReviewTelemetry(BasePlugin):
    """One trace per invocation, shared by CLI, Python and the ADK web UI."""

    def __init__(self) -> None:
        super().__init__(name="review_telemetry")
        self._runs: dict[str, ReviewRun] = {}

    async def before_run_callback(self, *, invocation_context) -> None:
        report = os.getenv("REVIEW_REPORT_METRICS") == "1"
        if report or any(os.getenv(key) for key in (
            "REVIEW_OTLP_TRACES_ENDPOINT", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"
        )):
            span = get_tracer().start_span(
                "code_review.review",
                context=Context(),
                attributes={"langfuse.observation.type": "chain"},
            )
            self._runs[invocation_context.invocation_id] = ReviewRun(span=span, report=report)

    async def after_run_callback(self, *, invocation_context) -> None:
        if run := self._runs.pop(invocation_context.invocation_id, None):
            run.finish()

    async def on_run_error_callback(self, *, invocation_context, error) -> None:
        if run := self._runs.pop(invocation_context.invocation_id, None):
            run.failed = True
            run.finish()

    async def on_event_callback(self, *, invocation_context, event) -> None:
        if event.error_code and (run := self._runs.get(invocation_context.invocation_id)):
            run.failed = True

    async def before_model_callback(self, *, callback_context, llm_request) -> None:
        if run := self._runs.get(callback_context.invocation_id):
            agent = callback_context.agent_name
            attributes = {"gen_ai.operation.name": "chat", "review.agent": agent}
            if llm_request.model:
                attributes["gen_ai.request.model"] = llm_request.model
            run.model_spans[agent] = run.child(f"model.{agent}", "generation", **attributes)
            run.model_calls += 1

    async def after_model_callback(self, *, callback_context, llm_response) -> None:
        run = self._runs.get(callback_context.invocation_id)
        if not run or llm_response.partial:
            return
        span = run.model_spans.pop(callback_context.agent_name, None)
        if span is None:
            return
        if llm_response.model_version:
            span.set_attribute("gen_ai.response.model", llm_response.model_version)
        if counts := _token_counts(llm_response.usage_metadata):
            run.tokens.update(counts)
            if len(counts) == len(TOKEN_ATTRIBUTES):
                run.usage_reported_calls += 1
            span.set_attributes({TOKEN_ATTRIBUTES[key]: value for key, value in counts.items()})
            span.set_attribute("langfuse.observation.usage_details", json.dumps(counts))
        if llm_response.error_code:
            run.failed = True
            span.set_status(StatusCode.ERROR)
        else:
            span.set_status(StatusCode.OK)
        span.end()

    async def on_model_error_callback(self, *, callback_context, llm_request, error) -> None:
        run = self._runs.get(callback_context.invocation_id)
        if run and (span := run.model_spans.pop(callback_context.agent_name, None)):
            span.set_status(StatusCode.ERROR)
            span.end()

    async def before_tool_callback(self, *, tool, tool_args, tool_context) -> None:
        if run := self._runs.get(tool_context.invocation_id):
            key = (tool.name, tool_context.function_call_id)
            run.tool_spans[key] = run.child(f"tool.{tool.name}", "tool", **{"review.agent": tool_context.agent_name})

    async def after_tool_callback(self, *, tool, tool_args, tool_context, result) -> None:
        self._end_tool(tool, tool_context, "error" in result if isinstance(result, dict) else False)

    async def on_tool_error_callback(self, *, tool, tool_args, tool_context, error) -> None:
        self._end_tool(tool, tool_context, failed=True)

    def _end_tool(self, tool, tool_context, failed: bool) -> None:
        run = self._runs.get(tool_context.invocation_id)
        if not run:
            return
        key = (tool.name, tool_context.function_call_id)
        if span := run.tool_spans.pop(key, None):
            span.set_status(StatusCode.ERROR if failed else StatusCode.OK)
            span.end()
