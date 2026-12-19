"""ADK callbacks for review, model and tool timings without payload capture."""

import json
import os
import sys
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from time import perf_counter

from google.adk.plugins.base_plugin import BasePlugin
from opentelemetry.context import Context
from opentelemetry.trace import Span, StatusCode, set_span_in_context

from .pricing import estimate_usd
from .tracing import get_tracer

_capture = ContextVar("review_metrics", default=None)
_active = ContextVar("active_review", default=None)


@contextmanager
def capture_metrics():
    """Collect just this request's metrics, including across ADK child tasks."""
    result = {}
    token = _capture.set(result)
    try:
        yield result
    finally:
        _capture.reset(token)


def trace_step(function):
    """Wrap a synchronous workflow node without recording its inputs or output."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        run = _active.get()
        if not run:
            return function(*args, **kwargs)
        name = function.__name__
        run.start_step(name)
        try:
            result = function(*args, **kwargs)
        except BaseException:
            run.end_step(name, failed=True)
            raise
        run.end_step(name)
        return result
    return wrapped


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
class StepRun:
    span: Span
    failed: bool = False
    started: float = field(default_factory=perf_counter)
    calls: int = 0
    priced: int = 0
    cost: float = 0.0
    tokens: Counter[str] = field(default_factory=Counter)


@dataclass
class ReviewRun:
    span: Span
    report: bool
    started: float = field(default_factory=perf_counter)
    model_spans: dict[str, Span] = field(default_factory=dict)
    models: dict[str, str] = field(default_factory=dict)
    tool_spans: dict[tuple[str, str | None], Span] = field(default_factory=dict)
    tokens: Counter[str] = field(default_factory=Counter)
    usage_reported_calls: int = 0
    model_calls: int = 0
    priced_calls: int = 0
    cost: float = 0.0
    active_steps: dict[str, StepRun] = field(default_factory=dict)
    steps: list[dict] = field(default_factory=list)
    capture: dict | None = None
    failed: bool = False

    errors: list[dict[str, str]] = field(default_factory=list)

    def record_error(self, name: str, code: str) -> None:
        # Never copy arbitrary provider error text into telemetry.
        self.failed = True
        known = {"MODEL_RETURNED_NO_CONTENT", "MAX_TOKENS", "SAFETY", "MALFORMED_FUNCTION_CALL",
                 "RESOURCE_EXHAUSTED", "DEADLINE_EXCEEDED", "RUN_ERROR", "AGENT_ERROR"}
        safe = str(code) if str(code) in known or str(code).isdigit() and len(str(code)) <= 3 else "ADK_ERROR"
        active = self.active_steps.get(name)
        if active:
            active.failed = True
            active.span.set_attribute("review.error_code", safe)
        elif name not in {step["name"] for step in self.steps}:
            name = "workflow"
        else:
            for step in reversed(self.steps):
                if step["name"] == name:
                    step["status"] = "error"
                    break
        error = {"step": name, "code": safe}
        if error not in self.errors:
            self.errors.append(error)
            self.span.add_event("review.error", {"review.step": name, "review.error_code": safe})

    def child(self, name: str, kind: str, **attributes: str) -> Span:
        step = self.active_steps.get(attributes.get("review.agent"))
        return get_tracer().start_span(
            name,
            context=set_span_in_context(step.span if step else self.span),
            attributes={"langfuse.observation.type": kind, **attributes},
        )

    def start_step(self, name: str, kind: str = "span") -> None:
        span = self.child(f"step.{name}", kind, **{"review.step": name})
        self.active_steps[name] = StepRun(span=span)

    def end_step(self, name: str, failed: bool = False) -> None:
        if active := self.active_steps.pop(name, None):
            failed = failed or active.failed
            span = active.span
            measurements = {
                "latency_ms": round((perf_counter() - active.started) * 1000, 3),
                "model_calls": active.calls,
                "estimated_cost_usd": round(active.cost, 12) if active.priced == active.calls else None,
                **{f"{k}_tokens": active.tokens.get(k, None if active.calls else 0) for k in TOKEN_ATTRIBUTES},
            }
            span.set_attributes({f"review.{k}": v for k, v in measurements.items() if v is not None})
            span.set_status(StatusCode.ERROR if failed else StatusCode.OK)
            span.end()
            self.steps.append({"name": name, "status": "error" if failed else "ok", **measurements})

    def finish(self) -> None:
        if _active.get() is self:
            _active.set(None)
        for span in (*self.model_spans.values(), *self.tool_spans.values()):
            span.set_status(StatusCode.ERROR)
            span.end()
        for name in list(self.active_steps):
            self.end_step(name, failed=True)
        self.span.set_status(StatusCode.ERROR if self.failed else StatusCode.OK)
        elapsed_ms = round((perf_counter() - self.started) * 1000, 3)
        tokens = {key: self.tokens.get(key, None if self.model_calls else 0) for key in TOKEN_ATTRIBUTES}
        metrics = {
            "latency_ms": elapsed_ms,
            "model_calls": self.model_calls,
            "usage_reported_calls": self.usage_reported_calls,
            "priced_calls": self.priced_calls,
            "estimated_cost_usd": round(self.cost, 12) if self.priced_calls == self.model_calls else None,
            **{f"{key}_tokens": value for key, value in tokens.items()},
        }
        self.span.set_attributes({f"review.{key}": value for key, value in metrics.items() if value is not None})
        self.span.end()
        metrics.update(trace_id=f"{self.span.get_span_context().trace_id:032x}",
                       status="error" if self.failed else "ok", steps=self.steps, errors=self.errors)
        if self.capture is not None:
            self.capture.update(metrics)
        if self.report:
            print(json.dumps({"event": "review_metrics", **metrics}), file=sys.stderr)


class ReviewTelemetry(BasePlugin):
    """One trace per invocation, shared by CLI, Python and the ADK web UI."""

    def __init__(self) -> None:
        super().__init__(name="review_telemetry")
        self._runs: dict[str, ReviewRun] = {}

    async def before_run_callback(self, *, invocation_context) -> None:
        report = os.getenv("REVIEW_REPORT_METRICS") == "1"
        if _capture.get() is not None or report or any(os.getenv(key) for key in (
            "REVIEW_OTLP_TRACES_ENDPOINT", "LANGFUSE_PROJECT_ID", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"
        )):
            span = get_tracer().start_span(
                "code_review.review",
                context=Context(),
                attributes={"langfuse.observation.type": "chain"},
            )
            run = ReviewRun(span=span, report=report, capture=_capture.get())
            self._runs[invocation_context.invocation_id] = run
            _active.set(run)

    async def before_agent_callback(self, *, agent, callback_context) -> None:
        if agent.name != "code_review" and (run := self._runs.get(callback_context.invocation_id)):
            run.start_step(agent.name, "agent")

    async def after_agent_callback(self, *, agent, callback_context) -> None:
        if run := self._runs.get(callback_context.invocation_id):
            run.end_step(agent.name)

    async def on_agent_error_callback(self, *, agent, callback_context, error) -> None:
        if run := self._runs.get(callback_context.invocation_id):
            run.record_error(agent.name, "AGENT_ERROR")
            run.end_step(agent.name, failed=True)

    async def after_run_callback(self, *, invocation_context) -> None:
        if run := self._runs.pop(invocation_context.invocation_id, None):
            run.finish()

    async def on_run_error_callback(self, *, invocation_context, error) -> None:
        if run := self._runs.pop(invocation_context.invocation_id, None):
            run.record_error("workflow", "RUN_ERROR")
            run.finish()

    async def on_event_callback(self, *, invocation_context, event) -> None:
        if event.error_code and (run := self._runs.get(invocation_context.invocation_id)):
            run.record_error(event.author, event.error_code)

    async def before_model_callback(self, *, callback_context, llm_request) -> None:
        if run := self._runs.get(callback_context.invocation_id):
            agent = callback_context.agent_name
            run.models[agent] = llm_request.model or ""
            attributes = {"gen_ai.operation.name": "chat", "review.agent": agent}
            if llm_request.model:
                attributes["gen_ai.request.model"] = llm_request.model
            run.model_spans[agent] = run.child(f"model.{agent}", "generation", **attributes)
            run.model_calls += 1
            if step := run.active_steps.get(agent):
                step.calls += 1

    async def after_model_callback(self, *, callback_context, llm_response) -> None:
        run = self._runs.get(callback_context.invocation_id)
        if not run or llm_response.partial:
            return
        span = run.model_spans.pop(callback_context.agent_name, None)
        if span is None:
            return
        if llm_response.model_version:
            span.set_attribute("gen_ai.response.model", llm_response.model_version)
        counts = _token_counts(llm_response.usage_metadata)
        model = run.models.pop(callback_context.agent_name, "")
        cost = estimate_usd(model, counts)
        if step := run.active_steps.get(callback_context.agent_name):
            step.tokens.update(counts)
            if cost is not None:
                step.priced += 1
                step.cost += cost
        if cost is not None:
            run.priced_calls += 1
            run.cost += cost
            span.set_attribute("review.estimated_cost_usd", cost)
            span.set_attribute("langfuse.observation.cost_details", json.dumps({"total": cost}))
        if counts:
            run.tokens.update(counts)
            if len(counts) == len(TOKEN_ATTRIBUTES):
                run.usage_reported_calls += 1
            span.set_attributes({TOKEN_ATTRIBUTES[key]: value for key, value in counts.items()})
            span.set_attribute("langfuse.observation.usage_details", json.dumps(counts))
        if llm_response.error_code:
            run.record_error(callback_context.agent_name, llm_response.error_code)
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
