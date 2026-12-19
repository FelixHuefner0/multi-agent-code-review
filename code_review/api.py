"""Local FastAPI interface for one complete ADK review per request."""

import os
from pathlib import PureWindowsPath
from typing import Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from observability.plugin import capture_metrics

from .agents.validator import validator
from .runner import review
from .schemas import CodeReview, ReviewRequest
from .tools.validation_tools import run_test

app = FastAPI(title="Multi-Agent Code Review", version="1.0")


class Usage(BaseModel):
    status: Literal["ok", "error"]
    latency_ms: float
    model_calls: int
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    estimated_cost_usd: float | None


class Step(Usage):
    name: str


class Metrics(Usage):
    trace_id: str
    errors: list[dict[str, str]]
    usage_reported_calls: int
    priced_calls: int
    steps: list[Step]


class ReviewResponse(BaseModel):
    review: CodeReview
    metrics: Metrics


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    # FastAPI's default validation response can echo submitted source.
    return JSONResponse(status_code=422, content={"detail": "Invalid ReviewRequest. See /docs."})


@app.get("/health")
async def health():
    """Process health only. No model calls, test runs or external probes."""
    return {"status": "ok", "validation": "docker" if run_test in validator.tools else "static"}


@app.post("/review", response_model=ReviewResponse)
async def run_review(request: ReviewRequest, response: Response):
    """Review UTF-8 source files using repository-relative paths."""
    paths = set()
    for file in request.files:
        path = PureWindowsPath(file.path)
        if (path.anchor or not path.parts or ".." in path.parts or ":" in file.path
                or "\x00" in file.path or path in paths or path.is_reserved()):
            raise HTTPException(422, "Expected distinct repository-relative paths.")
        paths.add(path)
    if run_test in validator.tools and os.getenv("SANDBOX") == "local":
        raise HTTPException(503, "Local execution is disabled for API requests.")
    with capture_metrics() as metrics:
        try:
            result = await review(request)
        except Exception:  # noqa: BLE001 - Provider exceptions may contain credentials or source.
            headers = {"X-Trace-Id": metrics["trace_id"]} if metrics.get("trace_id") else {}
            raise HTTPException(502, "Review failed. Check the model and validation service.", headers=headers) from None
    response.headers["X-Trace-Id"] = metrics["trace_id"]
    return ReviewResponse(review=result, metrics=Metrics.model_validate(metrics))
