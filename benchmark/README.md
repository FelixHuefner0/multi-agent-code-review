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

## HumanEvalFix development sample

[The initial sample](data/humanevalfix-python-dev.json) contains three pairs from the Python portion of HumanEvalFix. Each entry has a stable pair ID, a source revision, an upstream task ID and two variants. Each variant contains a `ReviewRequest` and its `expected_findings`. Send only the individual `request` to the reviewer and use its expected findings for scoring. The empty reference list for a corrected variant applies to the target defect. Evaluate any additional findings on their own evidence.

The sample comes from the [pinned OctoPack JSONL](https://raw.githubusercontent.com/bigcode-project/octopack/e17a8f6470264286bc6a52eb8263582083bf3bf6/evaluation/create/humaneval-x/data/python/data/humanevalpack.jsonl). Its SHA-256 is `b1376d72be4bd016a62ad043d9de3846edb8d63edf1222da802a31330c14c3a7`. The draw used seed `42` and sorted eligible upstream IDs. It selected `Python/99`, `Python/123`, and `Python/103` in that order. The upstream assertions failed on each of the buggy versions and passed on each of the corrected versions. The [MIT notices](data/HUMANEVALFIX-LICENSE.txt) accompany the sample.

To reproduce the draw, save the pinned JSONL as `humanevalpack.jsonl` and run the following from the repository root in PowerShell.

```powershell
@'
import json
from pathlib import Path

from benchmark.humanevalfix import draw_humanevalfix_ids

rows = [json.loads(line) for line in Path('humanevalpack.jsonl').read_text(encoding='utf-8').splitlines()]
print(draw_humanevalfix_ids(rows, seed=42, count=3))
'@ | .\.venv\Scripts\python.exe -
```

## Offline scoring

`score_findings` evaluates a variant against its reference findings. It matches by normalized repository-relative path, category, and a cause phrase in the finding title or explanation. `match_terms` lists alternative phrases for the known causes. The reference description serves as the phrase when aliases are absent. The comparison ignores case, extra whitespace, and Markdown backticks. Different wording can require additional annotated aliases.

Each prediction and reference can match once. Identical predictions after normalization share one matching candidate even when their model IDs differ. A match is a true positive, an unmatched reference is a missed finding, and an unmatched prediction is a false positive relative to the supplied labels. Localization is a separate measure over matched references with a known line. It checks the exact inclusive line range. When assignments have the same number of matches, the scorer prefers correct line matches and then references with known lines.

`score_pair` counts a pair as correct when the predicted findings cover every target in the faulty input and the corrected input reports none of those target causes. Pass only independently verified clean cases to `clean_false_positive_rate`. A corrected HumanEvalFix variant has a known fix for the target defect. Other findings on that variant may need separate adjudication.

Use `combine_scores` to sum counts within a dataset before reporting precision, recall and F1. An undefined metric is `None`. Run the offline regression tests in the project virtual environment.

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_benchmark_scoring.py
```

## Live development comparison

Run the committed HumanEvalFix sample with a signed-in Codex CLI and the project's Docker test sandbox. Every call uses `gpt-6.1-terra` with `medium` reasoning. The single reviewer uses the project's reviewer prompt and code-context renderer. The workflow uses the existing ADK graph and runs its Validator checks in Docker. Each of the six code versions goes to both variants as a separate review request.

From the repository root on Windows with Docker running in Ubuntu WSL, use these commands.

```powershell
wsl.exe -d Ubuntu --exec docker pull python:3.12-slim
.\.venv\Scripts\python.exe -m benchmark.run_comparison --wsl-distribution Ubuntu
```

For Docker available directly on the host, run the same Python command with no WSL argument. To write the report to another path, set `--output`. The default is `benchmark/results/humanevalfix-terra61-medium.json`.

The JSON records the Git revision, source and manifest versions, model settings, container image, raw findings, latency, and error status for each run. A successful empty review is an empty findings list. Timeout, invalid output, and runtime failure have separate statuses. Compare the variants on their common successful code versions and their common complete pairs. These development measurements use two concurrent requests.

## Open integration points

The current workflow can still report an `inconclusive` finding omitted by the reviewer during rebuttal. Confirm the intended withdrawal behavior with the architecture owner before measuring the effect of rebuttal. Coordinate live model checks and token and latency measurements with the Validator and Observability owners. [Architecture and ownership](../docs/architecture.md)
