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
For the long-term memory (embeddings of earlier findings): `ollama pull nomic-embed-text`.

## Run

```bash
# Command line: review files (optionally with the diff of the change)
python -m code_review examples/discount.py
python -m code_review src/app.py --diff change.diff --description "Fix parser" --json

# Web UI (http://localhost:8000, pick "code_review"); paste code or a ReviewRequest JSON
adk web .
```

Where sessions and memory live:

- `adk web .` keeps its sessions in `code_review/.adk/session.db` (ADK's default local
  storage), so they survive a restart. For a shared database pass a SQLAlchemy URL, e.g.
  `adk web . --session_service_uri "postgresql+psycopg://user:pw@host/db"`.
- `runner.review()` (CLI, benchmark) uses an in-memory session per review unless a
  `session_service` is passed.
- The long-term memory (earlier confirmed findings for the decider) is a separate database,
  `.memory/findings.sqlite` by default; see `LONG_TERM_MEMORY_URL` in `.env.example`.
  Both can point to the same Postgres database.

From Python (benchmark, integration tests):

```python
from code_review.runner import review
from code_review.schemas import ReviewRequest

result = await review(ReviewRequest(files=[{"path": "app.py", "content": source}]))
```

## Docker deployment

Run FastAPI and the ADK web UI locally with Docker Compose 2.24 or newer. Copy `.env.example`
to `.env` and select your model, then run:

```bash
docker compose up --build --wait
```

Open http://localhost:8000 and select `code_review`. The Docker app checks findings
with static analysis and runs without a Docker socket. For a local Ollama model,
the container connects to `http://host.docker.internal:11434` by default. On Linux,
configure Ollama to listen on an address reachable from the Docker bridge. The UI
port on the host can be changed through `REVIEW_PORT`. Stop it with `docker compose down`.

### Review API and deployment checks

The API listens on http://127.0.0.1:8001 (`REVIEW_API_PORT`). Open
[/docs](http://127.0.0.1:8001/docs) for Swagger UI. `GET /health` checks the
process and reports the validation mode. The model and Langfuse are external
dependencies. Both services are intended for local use and have no built-in authentication.

```bash
curl -sS http://127.0.0.1:8001/review -H 'Content-Type: application/json' \
  -d '{"files":[{"path":"app.py","content":"def total(price, quantity): return price"}],"description":"Return the total price."}'
```

`POST /review` accepts a ReviewRequest with repository-relative file paths
and optional diff and description. It returns `review` (CodeReview) and
`metrics` (including ordered steps). Match `X-Trace-Id` to `metrics.trace_id`.
Invalid input returns 422. Workflow failures return 502 with a generic message.
Direct host execution of submitted code via `SANDBOX=local` is refused (503).
For a host API with Docker sandbox validation, leave `REVIEW_STATIC_ONLY` unset,
use `SANDBOX=docker` and run `python -m uvicorn code_review.api:app --port 8001`
instead of the Compose API. The Compose services always use static validation.

Run these checks from the repository root in the project virtual environment.
The first request exercises the guard without a model. The second runs a
synthetic example through the configured model and checks usage and cost
coverage. It may incur provider fees. Add `--langfuse` to either command to
poll the [Observations API v2](https://langfuse.com/docs/api-and-data-platform/features/public-api)
for the same trace ID and step names. This needs read access to the project.

```bash
python -m observability.verify
python -m observability.verify --live --langfuse
python -m observability.verify --validator --langfuse
```

The validator demo uses an intentionally incorrect arithmetic function. It requires
static validation and checks that Langfuse received the validator step, its model
call and the mark_not_testable tool. A review without validation fails this check.

## Observability

Set `REVIEW_REPORT_METRICS=1` in `.env` to emit one JSON record per review on
stderr. It includes a trace ID, status, elapsed milliseconds, model-call count,
and the input, output and total tokens available from the model provider.
`usage_reported_calls` counts calls with input, output and total counts available.
If it is lower than `model_calls`, the report sums the counts that were available.
A count with no data is `null`. A review with no model calls reports zero tokens.

Each step records latency, status, model calls, available tokens and estimated
USD cost. Configure `REVIEW_PRICES_USD_PER_MILLION` in `.env` with the exact
LiteLLM model IDs used by the agents. For example, the following **illustrative**
rates would price 1,000 input and 500 output tokens at USD 0.003.

```dotenv
REVIEW_PRICES_USD_PER_MILLION='{"openai/my-model":{"input":1.0,"output":4.0}}'
```

Costs are simple input/output estimates. They exclude cache discounts, taxes,
hardware and energy. Local Ollama defaults to zero API fees unless overridden.
If any call lacks pricing or required usage, the review estimate is `null`.
`priced_calls` counts calls included in the estimate. Set the actual provider
rates before comparing paid models.

Set `LANGFUSE_PROJECT_ID` and `LANGFUSE_SECRET_KEY` for
[Langfuse OTLP export](https://langfuse.com/integrations/native/opentelemetry).
Legacy deployments may use `LANGFUSE_PUBLIC_KEY` in place of the project ID.
`LANGFUSE_BASE_URL` defaults to the EU cloud endpoint and can point to your own
Langfuse server. To also send traces to an OpenTelemetry collector, set
`REVIEW_OTLP_TRACES_ENDPOINT` to its HTTP traces endpoint (including `/v1/traces`).
Use a container-reachable address when running Compose. The trace contains the
review, executed workflow steps, and their model and tool calls. Exports
contain model names and usage counts. Prompts, source files, outputs and tool
arguments stay outside the exported spans. The selected model provider still
receives code. Recreate the containers after changing `.env`.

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
  api.py              FastAPI POST /review, GET /health and OpenAPI docs
  agent.py            root_agent: the workflow graph + bookkeeping nodes
  config.py           model per agent from .env (LiteLLM)
  schemas.py          shared data contracts (ReviewRequest, Finding, CodeReview, ...)
  memory.py           short-term memory: state keys, findings ledger, context budget
  runner.py           review(request) -> CodeReview
  agents/             supervisor.py, reviewer.py, validator.py
  tools/              sandbox.py, validation_tools.py, guardrails.py, long_term_memory.py
tests/
observability/        ADK telemetry plugin and OTLP export
examples/             small files with planted bugs
docs/architecture.md
```
