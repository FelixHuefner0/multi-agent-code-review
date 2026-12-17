"""Export only the spans created by the review telemetry plugin."""

import base64
import logging
import os
from functools import lru_cache

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Tracer

LOGGER = logging.getLogger(__name__)


def _exporters() -> list[OTLPSpanExporter]:
    exporters = []
    if endpoint := os.getenv("REVIEW_OTLP_TRACES_ENDPOINT"):
        exporters.append(OTLPSpanExporter(endpoint=endpoint, timeout=5))

    public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY")
    if public_key and secret_key:
        base_url = (os.getenv("LANGFUSE_BASE_URL") or "https://cloud.langfuse.com").rstrip("/")
        auth = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode("ascii")
        exporters.append(OTLPSpanExporter(
            endpoint=f"{base_url}/api/public/otel/v1/traces",
            headers={"Authorization": f"Basic {auth}", "x-langfuse-ingestion-version": "4"},
            timeout=5,
        ))
    elif public_key or secret_key:
        LOGGER.warning("Langfuse requires both LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY.")
    return exporters


@lru_cache(maxsize=1)
def get_tracer() -> Tracer:
    # A private provider leaves ADK's built-in instrumentation and global provider alone.
    provider = TracerProvider(resource=Resource({"service.name": "multi-agent-code-review"}))
    for exporter in _exporters():
        provider.add_span_processor(BatchSpanProcessor(exporter))
    return provider.get_tracer("code_review.observability")
