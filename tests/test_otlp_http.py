"""Send a real OTLP/HTTP batch over loopback, without external services or secrets."""

from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import httpx
import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from code_review.agents.reviewer import reviewer
from code_review.agents.supervisor import decider, planner
from code_review.api import app
from observability import plugin, tracing
from observability.verify import langfuse_client, verify_trace
from tests.conftest import text


def test_missing_conda_ca_path(monkeypatch, tmp_path):
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "missing-ca.pem"))
    with langfuse_client() as client:
        assert not client.is_closed


@pytest.mark.asyncio
async def test_review_reaches_both_http_receivers(monkeypatch, script):
    received = {}

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received[self.path] = (self.headers.get("Authorization"), self.headers.get("langfuse-project-id"), body)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-protobuf")
            self.end_headers()

    for key in ("HEADERS", "COMPRESSION", "TRACES_HEADERS", "TRACES_COMPRESSION"):
        monkeypatch.delenv(f"OTEL_EXPORTER_OTLP_{key}", raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("SANDBOX", "docker")
    script(planner, [text("PRIVATE_PLAN")])
    script(reviewer, [text({"findings": []})])
    script(decider, [text({"summary": "PRIVATE_SUMMARY", "recommendation": "approve"})])

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        base = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setenv("REVIEW_OTLP_TRACES_ENDPOINT", base + "/v1/traces")
        monkeypatch.setenv("LANGFUSE_BASE_URL", base)
        monkeypatch.setenv("LANGFUSE_PROJECT_ID", "dummy-project")
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", "dummy-secret")
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        provider = TracerProvider(shutdown_on_exit=False)
        try:
            for exporter in tracing._exporters():
                provider.add_span_processor(BatchSpanProcessor(exporter))
            monkeypatch.setattr(plugin, "get_tracer", lambda: provider.get_tracer("test"))
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/review", json={"files": [{"path": "app.py", "content": "PRIVATE_CODE"}]})
            assert response.status_code == 200
            assert provider.force_flush(timeout_millis=10000)
        finally:
            provider.shutdown()
            server.shutdown()
            worker.join()

    assert received["/v1/traces"][:2] == (None, None)
    assert received["/api/public/otel/v1/traces"][:2] == ("Bearer dummy-secret", "dummy-project")
    for _, _, body in received.values():
        assert b"PRIVATE_" not in body
        data = ExportTraceServiceRequest.FromString(body)
        spans = [s for resource in data.resource_spans for scope in resource.scope_spans for s in scope.spans]
        assert {s.trace_id.hex() for s in spans} == {response.headers["x-trace-id"]}
        assert {"code_review.review", "step.reviewer", "model.reviewer", "step.assemble_review"} <= {
            s.name for s in spans
        }


@pytest.mark.parametrize("validator", [False, True])
def test_langfuse_readback_matches_trace_id(monkeypatch, validator):
    monkeypatch.setenv("LANGFUSE_PROJECT_ID", "project")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "dummy-secret")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://langfuse.example")

    def respond(request):
        assert request.url.path == "/api/public/v2/observations"
        assert request.url.params["traceId"] == "abc"
        assert request.headers["langfuse-project-id"] == "project"
        assert request.headers["authorization"] == "Bearer dummy-secret"
        names = ["code_review.review", "step.reviewer", "model.reviewer"]
        if validator:
            names.extend(["step.validator", "model.validator", "tool.mark_not_testable"])
        return httpx.Response(200, json={"data": [{"traceId": "abc", "name": name} for name in names]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        verify_trace(client, {"trace_id": "abc", "steps": [{"name": "reviewer"}], "model_calls": 1},
                     validator=validator)
        if not validator:
            monkeypatch.setattr("observability.verify.time.sleep", lambda _: None)
            with pytest.raises(SystemExit, match="expected observations"):
                verify_trace(client, {"trace_id": "abc", "steps": [], "model_calls": 1}, validator=True)
