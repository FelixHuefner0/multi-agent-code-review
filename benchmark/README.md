# Benchmark setup

Part 3 starts from application revision `1279973`. The initial checks use the repository's existing reviewer prompts, workflow, and deterministic test suite.

## Run the baseline checks

Use Python 3.12 and run the checks from the repository root. To create a virtual environment on Windows with Python 3.12 registered with the Python launcher, run `py -3.12 -m venv .venv`.

With the project virtual environment in place, run these PowerShell commands.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest
```

The default test suite uses scripted model responses and runs offline. GitHub Actions uses Python 3.12 and runs Ruff and pytest. [CI workflow](../.github/workflows/ci.yml)

## Baseline results

The baseline was recorded on 2026-12-06 in a standard `.venv` with CPython 3.12.16 on Windows x64. The main dependencies resolved to `google-adk==2.16.0`, `litellm==1.96.2`, `python-dotenv==1.2.4`, `pytest==9.2.0`, `pytest-asyncio==1.5.0`, and `ruff==0.17.6`.

### Lint

`ruff check .` reported `All checks passed!`

### Offline tests

`pytest` passed all 16 tests covering the workflow, review state, tools, and model configuration.

### Dependency check

`pip check` initially reported missing `filelock` and `hf-xet` for `huggingface-hub==2.6.0`. Installing them in the virtual environment resolved the check. If the same issue occurs in a fresh environment, run these commands.

```powershell
.\.venv\Scripts\python.exe -m pip install "filelock==4.3.3" "hf-xet==1.8.0"
.\.venv\Scripts\python.exe -m pip check
```

## Open integration points

The current workflow can still report an `inconclusive` finding omitted by the reviewer during rebuttal. Confirm the intended withdrawal behavior with the architecture owner before measuring the effect of rebuttal. Coordinate live model checks and token and latency measurements with the Validator and Observability owners. [Architecture and ownership](../docs/architecture.md)
