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

## Benchmark

The paired benchmark measures whether the reviewer finds known defects and whether test evidence improves those reviews. The development split has 30 code versions. The held-out split has 80 versions from HumanEvalFix, CWEval and SWR-Bench. [Method and run commands](benchmark/README.md#benchmark-approach) · [Held-out results](benchmark/data/public-pair-holdout-results.md)

## Tests

```bash
pytest            # deterministic tests: scripted models, no LLM, no Docker
pytest -m llm     # tests that call the real model from .env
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
examples/             small files with planted bugs
docs/architecture.md
```
