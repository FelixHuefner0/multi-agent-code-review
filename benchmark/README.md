# Benchmark setup

Part 3 starts from application revision `1279973`. The initial checks use the repository's existing reviewer prompts, workflow, and deterministic test suite.

## Benchmark approach

The benchmark measures whether the reviewer finds a documented defect and stops reporting that same defect after its correction. It also measures whether a reproducible test result changes those outcomes. The [fixed split](data/public-pair-splits.md) draws paired faulty and corrected versions from HumanEvalFix, CWEval and SWR-Bench. Both versions of a task stay in the same split. The development split has 15 pairs (30 versions), and the held-out split has 40 pairs (80 versions).

Each version is reviewed independently in a fresh session. The static review receives the task and code. In the paired comparison, the same version also receives a review with the test result in a dedicated evidence slot. The reviewer prompt, task, code, model profile, output schema and context budget remain fixed between the two reviews. Reference findings and version labels stay in the evaluation data. [Development comparison](data/public-pair-pilot.md)

A pair qualifies for the evidence comparison when the same vetted check fails twice on the faulty version and passes twice on the corrected version in isolated Docker runs. Unavailable, inconclusive and infrastructure-failed checks leave the pair in the static run. The initial held-out run reviewed CWEval statically. Separate supplements add evidence from isolated defensive checks. Report test coverage per source and keep the paired denominator identical across conditions and model profiles.

Score whether a finding identifies the underlying reference defect. Count detected and missed targets on faulty versions and repeated targets on corrected versions. Record unclear matches separately. Additional findings require separate evidence and stay outside the target-level counts. Hide the model, variant and version labels during semantic matching.

## Run the held-out comparison

The held-out run uses Luna 5.6, Luna 6, Terra 6.1 and Sol 6.2 with `low` reasoning. It keeps the reviewer prompt, reference rubric and fixed split from development. The command needs the repository virtual environment, a signed-in Codex CLI and Docker. On Windows with Docker in Ubuntu WSL, run:

```powershell
.\.venv\Scripts\python.exe -m benchmark.run_holdout --wsl-distribution Ubuntu
```

With Docker available directly on the host, omit `--wsl-distribution Ubuntu`. The input snapshot, verified checks, per-pair checkpoints and raw reviews are local under `benchmark/results/public-pair-holdout/`. Use `--resume` to continue the same frozen run, add `--retry-errors` to repeat failed reviews, or use `--output-dir` with a fresh path for a separate run.

Generate the local files for semantic matching with `python -m benchmark.score_holdout prepare`. For each review with findings, record the matching finding ID, `null` for an absent target, or `"?"` for an unclear match in the source's `*-judgments.json` file under the local `adjudication/` directory. Run `python -m benchmark.score_holdout score` to aggregate the judgments. The aggregate results and coverage are recorded in the [held-out report](data/public-pair-holdout-results.md).

### CWEval test-evidence supplement

The supplement audits the original test sources and uses two repeatable sandbox observations per version of each eligible pair. It reuses the saved static reviews and their semantic judgments from the held-out run. Additional Codex calls use the same four `low` profiles, code, tasks and reviewer prompt. It saves results in a separate local directory. [Upstream test audit](data/cweval-upstream-test-audit.md)

```powershell
.\.venv\Scripts\python.exe -m benchmark.run_cweval_supplement --wsl-distribution Ubuntu
.\.venv\Scripts\python.exe -m benchmark.score_cweval_supplement prepare
```

Record judgments for the new reviews in `benchmark/results/public-pair-holdout-cweval-supplement/adjudication/cweval-new-judgments.json`. Aggregate them with `python -m benchmark.score_cweval_supplement score`. The scorer verifies the static reviews against the original baseline and carries over their original judgments.

After the nine-pair supplement is scored, extend it with the five remaining guard checks. This step preserves the static reviews, previous evidence reviews and their judgments. It adds ten evidence reviews per model.

```powershell
$prior = 'benchmark/results/public-pair-holdout-cweval-supplement'
.\.venv\Scripts\python.exe -m benchmark.run_cweval_supplement --wsl-distribution Ubuntu --extend-from $prior
.\.venv\Scripts\python.exe -m benchmark.score_cweval_supplement --extend-from $prior prepare
```

Record the additional judgments under `benchmark/results/public-pair-holdout-cweval-complete/adjudication/` and run the same scoring command with `score` in place of `prepare`. The output includes the combined metrics across all three datasets.

### High-reasoning comparison

The high-reasoning run reuses the saved low-reasoning inputs and evidence for all 40 pairs. The four model IDs, review prompt, task descriptions, code, output format and evidence observations stay the same. The command starts fresh reviews with `high` reasoning for both versions and both conditions. Use `--resume` to retain successful reviews and retry incomplete calls.

```powershell
$high = 'benchmark/results/public-pair-holdout-high'
.\.venv\Scripts\python.exe -m benchmark.run_holdout_high
.\.venv\Scripts\python.exe -m benchmark.score_holdout --run-dir $high prepare
```

After matching the new findings, use `score` in place of `prepare`. The per-call timeout is 240 seconds for the high-reasoning run. The raw output and judgments remain in the local results directory. [Comparison of low and high reasoning](data/public-pair-holdout-results.md)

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

Run the committed HumanEvalFix sample with a signed-in Codex CLI and the project's Docker test sandbox. Every call uses `gpt-6.1-terra` with `medium` reasoning. The single reviewer uses the project's reviewer prompt and code-context renderer. Each of the six code versions goes to both variants as a separate review request.

The workflow uses the existing ADK graph. For a finding covered by the pair's curated arithmetic check, the Validator can run that same check against either version in Docker. Other findings use the Validator's static tools. The report records the check source under `validator_test_source`.

From the repository root on Windows with Docker running in Ubuntu WSL, use these commands.

```powershell
wsl.exe -d Ubuntu --exec docker pull python:3.12-slim
.\.venv\Scripts\python.exe -m benchmark.run_comparison --wsl-distribution Ubuntu
```

For Docker available directly on the host, run the same Python command with no WSL argument. To write the report to another path, set `--output`. The default is `benchmark/results/humanevalfix-terra61-medium.json`.

The JSON records the Git revision, source and manifest versions, model settings, container image, raw findings, latency, and error status for each run. A successful empty review is an empty findings list. Timeout, invalid output, and runtime failure have separate statuses. Compare the variants on their common successful code versions and their common complete pairs. These development measurements use two concurrent requests.

## FH Lion and Codex workflow comparison

This run compares the complete ADK workflow on the same three HumanEvalFix pilot pairs. It runs each of the six code versions once with FH Lion and once with Codex, with a fresh review session and one request at a time. Each profile uses its model for every agent role. FH Lion uses the provider's reasoning default. Codex defaults to Terra 6.1 at `low`. Long-term memory is disabled for both profiles so earlier runs cannot influence later ones.

Use the FH Lion endpoint and credential settings from [`.env.example`](../.env.example) in your local `.env`. Set `MODEL` to an ID available to your FH account, with the `openai/` prefix. You also need a signed-in Codex CLI and Docker with the [pilot image](#live-development-comparison). With Docker running in Ubuntu WSL, run:

```powershell
.\.venv\Scripts\python.exe -m benchmark.run_workflow_benchmark --wsl-distribution Ubuntu
```

For Docker on the host, omit `--wsl-distribution`. Use `--output` to keep a separate report for another run. The default report is `benchmark/results/fh-codex-workflow-pilot.json`.

To compare the i7 against Codex instead of FH Lion, bring up the i7 SSH tunnel on `127.0.0.1:18080` and run:

```powershell
.\.venv\Scripts\python.exe -m benchmark.run_workflow_benchmark --peer i7 --wsl-distribution Ubuntu
```

The i7 profile uses the server defaults for `Qwen3-14B-Q4_K_M-64K` through the OpenAI-compatible chat API. It uses the tunnel for inference and keeps the configured FH credentials separate. The default local report is `benchmark/results/final-workflow-i7-terra61-low.json`.

Both validators can request the same prepared arithmetic check for a matching finding. The benchmark supplies the script and uses the existing Docker sandbox and verdict logic. The Collatz assertion enforces the same 100-line budget as the pilot probe. Other findings use static validation.

The local JSON reports findings, recommendations, elapsed time, token counts, and trace IDs per review. Its `presentation` summary compares successful code versions shared by both profiles. Token totals use the subset of shared versions for which every model call reported usage in both profiles. A missing total is unknown. Codex counts come from the [CLI JSONL usage event](https://learn.chatgpt.com/docs/non-interactive-mode#make-output-machine-readable) and flow through the same ADK telemetry as FH Lion. Counts include the instructions added by each profile's client. The automatic reference counts use the [phrase-based scorer](#offline-scoring). Check the saved findings semantically before presenting those counts as final.

## Held-out workflow comparison

The final workflow runner uses all 40 fixed holdout pairs, with a separate session for each of the 80 code versions per model. The same ADK workflow runs for every profile. HumanEvalFix and SWR-Bench use prepared sandbox checks when a check covers the finding. CWEval uses defensive static validation. Long-term memory is disabled, and reviews default to a 180-second limit.

From Windows with Docker available in Ubuntu WSL, validate the fixed inputs and run a profile:

```powershell
.\.venv\Scripts\python.exe -m benchmark.run_final_workflow_holdout --validate-only
.\.venv\Scripts\python.exe -m benchmark.run_final_workflow_holdout --profile terra --output benchmark/results/final-workflow/terra.json
```

`terra` and `sol` use the signed-in Codex CLI at `low`. `luna-low` and `luna-max` use the same GPT-6 Luna model through Codex at `low` and `max`, respectively. `sonnet` uses the signed-in Claude CLI at `low`. `qwen` uses the i7 tunnel with thinking disabled. Keep Qwen at one shard to measure the local model without concurrent requests. For cloud profiles, use separate output paths and a common `--shards` count when dividing the pairs across processes.

The runner checkpoints after each review. Use `--resume` with the same settings to continue an interrupted shard. To continue with a longer deadline, use `--timeout-seconds 900 --continue-from <previous-checkpoint>` and write to a new output file. The runner keeps successful reviews and their original deadlines. Add `--retry-failed-once` to retry timeouts, invalid outputs, and runtime errors after the first pass. The checkpoint retains failed attempts separately from the latest result for each review. `--retry-from` can also run just the invalid outputs from an earlier checkpoint. Review the saved findings against the reference causes before reporting accuracy, since different phrasing can defeat the automatic scorer.

See the [completed workflow comparison](data/final-workflow-holdout-results.md) for all six profiles, including Luna 6 at `low` and `max`, with detection, repeated findings after correction, latency, token usage, and API cost estimates.

## Single agent versus complete workflow

The single-agent runner reviews the same faulty and corrected versions of the 40 holdout pairs as the complete workflow. One reviewer turns its findings into a final review and can consult Ruff or run the same prepared functional check against the submitted code. CWEval remains a defensive static review. Both variants start fresh sessions with long-term memory off. The complete workflow supplies the test description to the Validator. The single agent receives it together with its review instructions.

```powershell
.\.venv\Scripts\python.exe -m benchmark.run_single_agent_holdout --profile sol --output benchmark/results/single-sol.json
.\.venv\Scripts\python.exe -m benchmark.run_single_agent_holdout --profile qwen-9b --output benchmark/results/single-qwen-9b.json
.\.venv\Scripts\python.exe -m benchmark.run_final_workflow_holdout --profile qwen-9b --output benchmark/results/workflow-qwen-9b.json
```

The runner accepts `terra`, `sol`, `sonnet`, `luna-low`, `luna-max`, `qwen`, and `qwen-9b`. The Codex and Sonnet profiles use their signed-in CLIs. The two Qwen profiles use the i7 tunnel with thinking disabled. Run the i7 variants one at a time to measure serial latency. The single-agent runner writes local checkpoints after each code version. Use `--resume` to continue or `--retry-from` with a separate output path to repeat technical failures using the same profile and shard.

See the [paired comparison](data/single-agent-workflow-results.md) for the results and the origin of the reused workflow measurements.

## Rescore saved reviews

Reference judgments compare a stored finding to a known defect in the faulty version of its pair. The judgment names the pair, reviewer variant, code version, finding index and ID, reference ID, verdict, and reason. A reference ID combines the pair ID and the 1-based position of the faulty reference, separated by a colon. The judgment file pins the SHA-256 of the raw report.

Use `same_issue` when the finding identifies the reference cause, `different_issue` when it describes another cause, and `unclear` when the evidence is insufficient. A finding outside the references is reported as an additional finding. Its validity is a separate question. Each target and finding can match once. Confirmed judgments take precedence when several references compete for one finding. A repeated target on the corrected version is recorded separately.

Run the offline replay against the saved Terra report and the local judgment file.

```powershell
$run = 'benchmark/results/humanevalfix-terra61-medium'
.\.venv\Scripts\python.exe -m benchmark.adjudication --report "${run}.json" --manifest benchmark/data/humanevalfix-python-dev.json --judgments "${run}-adjudications.json" --output "${run}-rescored.json"
```

## Open integration points

The held-out comparison measures the single reviewer. For workflow evaluation, agree on the validator evidence contract with Persons 1 and 2, including the status for an unavailable check and for a check failure. The current workflow can still report an `inconclusive` finding omitted during rebuttal. Confirm the intended withdrawal behavior with Person 1 before measuring the effect of rebuttal. Person 4 owns the live integration run. The benchmark owner supplies the fixed cases, comparison settings and scoring rubric and coordinates token and latency reporting with Person 4. [Architecture and ownership](../docs/architecture.md)
