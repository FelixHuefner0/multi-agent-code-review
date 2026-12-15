# Coding agent instructions

Use the existing Google ADK 2.x `Workflow` graph, structured outputs, and session state. Keep changes small and update the architecture document in the same PR when a change affects the design. [Architecture](docs/architecture.md)

## Team ownership

| Person | Area | Owned code and responsibilities |
| --- | --- | --- |
| 1 | Architecture and setup | `agent.py`, `config.py`, `schemas.py`, `memory.py`, `runner.py`, and `agents/supervisor.py` under `code_review/`. Owns orchestration, short-term memory, shared interfaces, and integration PR review. |
| 2 | Tools and memory | `code_review/tools/` and `code_review/agents/validator.py`. Owns tool integration, structured tool inputs, long-term memory, and guardrails. |
| 3 | Evaluation and benchmarking | `code_review/agents/reviewer.py` and `benchmark/`. Owns the reviewer, benchmark data, baselines, and evaluation metrics. |
| 4 | Observability and deployment | `observability/`, Docker deployment, and integration tests. Owns Langfuse and OpenTelemetry integration, token and latency reporting, and live-model tests. |

Coordinate changes to the workflow, schemas, state keys, runner, or model configuration with Person 1 and the affected owners. Use `code_review.runner.review(request) -> CodeReview` for full-workflow benchmark runs and integration tests. Create models through `code_review.config.get_model(role)`. Agents exchange structured data through session state and read state in prompts through `{key}` placeholders. [Shared interfaces](docs/architecture.md#5-shared-interfaces-change-only-with-the-team)

## Part 3 working area

- Edit `code_review/agents/reviewer.py` to improve the initial review and rebuttal prompts. Both steps return `FindingList`. Tool use belongs to the Validator. Keep the existing finding ID when restating a disputed finding. The workflow allows one rebuttal round.
- Add dataset loaders, reference findings, benchmark runners, baselines, and scoring under `benchmark/`. Include clean examples and compare the single-reviewer baseline and full workflow with the same model and review inputs. The architecture document describes the proposed datasets, additional baselines, and ablations. [Benchmark proposal](docs/architecture.md#7-benchmark-proposal-owner-person-3)
- Add deterministic tests for reviewer and benchmark changes under `tests/`. Coordinate benchmark variants that alter routing with Person 1. Coordinate token and latency measurements with Person 4.

## Setup and checks

Use Python 3.12 and run these commands from the repository root in the project virtual environment. GitHub Actions runs lint and the default test suite. [Setup](README.md#setup) · [CI workflow](.github/workflows/ci.yml)

| Command | Purpose |
| --- | --- |
| `python -m pip install -r requirements.txt` | Install project and test dependencies. |
| `ruff check .` | Run lint. |
| `pytest` | Run deterministic tests offline with scripted models. |
| `pytest -m llm` | Run live-model integration tests when available, with a configured model. |

Run lint and the default test suite before opening a PR. Keep `.env` and credentials local and use `.env.example` for shared configuration examples.
