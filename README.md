# Multi-Agent Code Review

Specialised agents review code together. A **reviewer** reports candidate issues, a
**validator** tries to reproduce each one with a test in a sandbox, the reviewer may
contest a refuted finding once, and a **supervisor** plans the review and writes the
final verdict. Built with [Google ADK 2.x](https://adk.dev/2.0/).

Design, research background and the team split: [docs/architecture.md](docs/architecture.md).

## Setup

Requires Python 3.12 and Docker Desktop (for the test sandbox).

```bash
py -3.12 -m venv .venv                # Linux/macOS: python3.12 -m venv .venv
.venv\Scripts\activate                # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                  # choose a model: Ollama, LiteLLM proxy or FH Lion
docker pull python:3.12-slim          # sandbox image
```

For the local default model: `ollama pull qwen3:14b`.

## Run

```bash
# Command line: review files (optionally with the diff of the change)
python -m code_review examples/discount.py
python -m code_review src/app.py --diff change.diff --description "Fix parser" --json

# Web UI (http://localhost:8000, pick "code_review"); paste code or a ReviewRequest JSON
adk web .
```

From Python (benchmark, integration tests):

```python
from code_review.runner import review
from code_review.schemas import ReviewRequest

result = await review(ReviewRequest(files=[{"path": "app.py", "content": source}]))
```

## Docker deployment

Run the ADK web UI locally with Docker Compose 2.24 or newer. Copy `.env.example`
to `.env` and select your model, then run:

```bash
docker compose up --build --wait
```

Open http://localhost:8000 and select `code_review`. The Docker app checks findings
with static analysis and runs without a Docker socket. For a local Ollama model,
the container connects to `http://host.docker.internal:11434` by default. On Linux,
configure Ollama to listen on an address reachable from the Docker bridge. The UI
port on the host can be changed through `REVIEW_PORT`. Stop it with `docker compose down`.

## Observability

Set `REVIEW_REPORT_METRICS=1` in `.env` to emit one JSON record per review on
stderr. It includes a trace ID, status, elapsed milliseconds, model-call count,
and the input, output and total tokens available from the model provider.
`usage_reported_calls` counts calls with input, output and total counts available.
If it is lower than `model_calls`, the report sums the counts that were available.
A count with no data is `null`. A review with no model calls reports zero tokens.

Set `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` to send traces to Langfuse.
`LANGFUSE_BASE_URL` defaults to the EU cloud endpoint and can point to your own
Langfuse server. To also send traces to an OpenTelemetry collector, set
`REVIEW_OTLP_TRACES_ENDPOINT` to its HTTP traces endpoint (including `/v1/traces`).
Use a container-reachable address when running Compose. The trace contains the
review, each model call and each tool call, with timing and status. Exports
contain model names and usage counts. Prompts, source files, outputs and tool
arguments stay outside the exported spans.

## Benchmark

The paired benchmark measures whether the reviewer finds known defects and whether test evidence improves those reviews. The development split has 30 code versions. The held-out split has 80 versions from HumanEvalFix, CWEval and SWR-Bench. [Method and run commands](benchmark/README.md#benchmark-approach) · [Held-out results](benchmark/data/public-pair-holdout-results.md)

## Tests

```bash
pytest            # deterministic tests: scripted models, no LLM, no Docker
pytest -m llm     # clean-code and correctness reviews using the configured model and static validation
pytest -m docker  # the sandbox really enforces its limits (needs Docker running)
ruff check .      # lint
```

## Layout

```
code_review/
  agent.py            root_agent: the workflow graph + bookkeeping nodes
  config.py           model per agent from .env (LiteLLM)
  schemas.py          shared data contracts (ReviewRequest, Finding, CodeReview, ...)
  memory.py           short-term memory: state keys, findings ledger, context budget
  runner.py           review(request) -> CodeReview
  agents/             supervisor.py, reviewer.py, validator.py
  tools/              sandbox.py, validation_tools.py
tests/
observability/        ADK telemetry plugin and OTLP export
examples/             small files with planted bugs
docs/architecture.md
```
