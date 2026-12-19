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


def langfuse_config() -> tuple[str, dict[str, str]] | None:
    project_id = os.getenv("LANGFUSE_PROJECT_ID")
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY")
    base_url = (os.getenv("LANGFUSE_BASE_URL") or "https://cloud.langfuse.com").rstrip("/")
    if project_id and secret_key:
        return base_url, {"Authorization": f"Bearer {secret_key}", "langfuse-project-id": project_id}
    if public_key and secret_key:  # Older self-hosted deployments with key pairs.
        auth = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode("ascii")
        return base_url, {"Authorization": f"Basic {auth}"}
    if project_id or public_key or secret_key:
        LOGGER.warning("Langfuse requires a project ID (or legacy public key) and a secret key.")
    return None


def _exporters() -> list[OTLPSpanExporter]:
    exporters = []
    if endpoint := os.getenv("REVIEW_OTLP_TRACES_ENDPOINT"):
        exporters.append(OTLPSpanExporter(endpoint=endpoint, timeout=5))

    if config := langfuse_config():
        base_url, headers = config
        exporters.append(OTLPSpanExporter(
            endpoint=f"{base_url}/api/public/otel/v1/traces",
            headers={**headers, "x-langfuse-ingestion-version": "4"},
            timeout=5,
        ))
    return exporters


@lru_cache(maxsize=1)
def get_tracer() -> Tracer:
    # A private provider leaves ADK's built-in instrumentation and global provider alone.
    provider = TracerProvider(resource=Resource({"service.name": "multi-agent-code-review"}))
    for exporter in _exporters():
        provider.add_span_processor(BatchSpanProcessor(exporter))
    return provider.get_tracer("code_review.observability")
