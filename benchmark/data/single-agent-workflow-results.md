# Single agent versus complete workflow

Each profile attempted reviews on the faulty and corrected versions of the same 40 holdout pairs in both variants. The holdout has 19 HumanEvalFix, 14 CWEval, and seven SWR-Bench pairs. Each code version was reviewed in a fresh session with long-term memory off.

The single agent finds and evaluates issues in one session. The workflow uses its existing supervisor, reviewer, and validator. Both can consult Ruff and execute the same prepared functional checks for HumanEvalFix and SWR-Bench. CWEval uses defensive static review. The single agent sees the prepared check description in its initial prompt. In the workflow, that description is provided to the Validator.

The expanded comparison adds single-agent runs for Sol and Sonnet at `low` and Luna at `max`, matched against their completed [workflow measurements](final-workflow-holdout-results.md). The Qwen3 14B workflow measurements are also reused. The paired Terra and Luna `low` comparisons use separate workflow runs from the earlier model benchmark. Luna `low` found 33 references in the earlier workflow run and 31 in the run used here. Qwen3.5 9B was measured in both variants on the i7 with one active review at a time. For this 9B profile, the single-agent runner removes each tool after its first use and requests structured output once no tools remain. This enforces the once-per-tool rule from the single-agent prompt. The 9B results use that completed run after the initial format and tool-loop probe. The Qwen3.5 9B workflow started at a 180-second review deadline, continued from its checkpoint with 600 seconds, and began retrying recorded technical failures at 900 seconds. Completed reviews were retained when increasing the deadline.

## Results

| Profile | Variant | Found / 40 | Missed | Same defect after fix | Median per review | Review time sum | Input tokens | Output tokens | Total tokens | API estimate |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Qwen3.5 9B Q8_0, thinking off | Single agent | 22/40 | 18 | 1/40 | 3.32 s | 5.86 min | 260,122 | 16,604 | 276,726 | — |
| Qwen3.5 9B Q8_0, thinking off | Workflow | 20/40 | 20 | 0/40 | 28.14 s | 44.15 min | 657,016 | 172,526 | 829,542 | — |
| Qwen3 14B Q4_K_M, thinking off | Single agent | 25/40 | 15 | 2/40 | 2.71 s | 3.31 min | 117,860 | 10,932 | 128,792 | — |
| Qwen3 14B Q4_K_M, thinking off | Workflow | 31/40 | 9 | 4/40 | 25.07 s | 35.68 min | 451,470 | 109,071 | 560,541 | — |
| Qwen4 35B A3B (FH), thinking off | Single agent | 39/40 | 1 | 1/40 | 2.12 s | 2.87 min | 274,786 | 26,137 | 300,923 | — |
| Qwen4 35B A3B (FH), thinking off | Workflow | 38/40 | 2 | 0/40 | 7.23 s | 9.40 min | 541,948 | 113,496 | 655,444 | — |
| Luna 6 low | Single agent | 33/40 | 7 | 1/40 | 24.84 s | 34.87 min | 4,339,436 | 25,089 | 4,364,525 | $0.45 |
| Luna 6 low | Workflow | 31/40 | 9 | 1/40 | 51.56 s | 66.57 min | 8,564,278 | 50,093 | 8,614,371 | $0.88 |
| Luna 6 max | Single agent | 38/40 | 2 | 0/40 | 35.93 s | 53.16 min | 3,863,703 | 113,420 | 3,977,123 | $0.44 |
| Luna 6 max | Workflow | 37/40 | 3 | 0/40 | 66.84 s | 96.56 min | 7,627,891 | 188,565 | 7,816,456 | $0.86 |
| Terra 6.1 low | Single agent | 39/40 | 1 | 0/40 | 19.33 s | 25.79 min | 2,528,840 | 13,585 | 2,542,425 | $2.60 |
| Terra 6.1 low | Workflow | 38/40 | 2 | 0/40 | 48.49 s | 64.07 min | 7,379,077 | 43,162 | 7,422,239 | $7.59 |
| Sonnet 5.5 low | Single agent | 40/40 | 0 | 0/40 | 10.25 s | 14.09 min | 989,287 | 53,940 | 1,043,227 | $2.52 |
| Sonnet 5.5 low | Workflow | 38/40 | 2 | 0/40 | 36.26 s | 49.10 min | 2,395,955 | 187,168 | 2,583,123 | $6.66 |
| Sol 6.2 low | Single agent | 39/40 | 1 | 0/40 | 20.26 s | 34.48 min | 2,637,780 | 15,636 | 2,653,416 | $5.43 |
| Sol 6.2 low | Workflow | 39/40 | 1 | 0/40 | 55.65 s | 74.84 min | 8,745,611 | 60,111 | 8,805,722 | $18.09 |

A detection identifies the known defect’s cause in the final structured review. A reference is repeated when the same defect is reported on the corrected version. Other findings on corrected versions require their own labels to estimate the general false-positive rate.

Timing and tokens cover code versions with a valid review in both variants. Summed review time can exceed elapsed time when cloud shards run concurrently. API cost estimates use the [project’s documented standard rates](final-workflow-holdout-results.md#time-tokens-and-estimated-api-costs), with all input tokens priced at the regular rate. The cost estimates cover the Codex and Claude profiles. The benchmark measured token usage for the Qwen profiles and left their costs unestimated.

An intermediate Qwen3.5 9B checkpoint held 80 valid single-agent reviews and 72 valid workflow reviews. The eight pending workflow reviews were all on corrected versions. A separate 75-second Python/106 trace is diagnostic and excluded from the benchmark.

In the diagnostic replay, the Supervisor planner returned after about eight seconds. The Reviewer then issued a model request that was still unanswered at the 75-second deadline. The Validator was never reached. The prepared arithmetic check finished independently in less than one second and distinguished the faulty and corrected versions.

With only a 2,048-token cap, Python/106 returned `finish_reason=length` and an unfinished JSON string. A prompt asking for shorter explanations produced the same failure. The recovery constrained explanation strings to 320 characters and suggested fixes to 200 characters in the Reviewer’s and rebuttal agent’s finding schema, with a compact-output instruction. The reported recovery used 8,192 output tokens per model call, 150 seconds per call, and 300 seconds per review. This recovered 8 valid corrected-version workflow reviews using modified output constraints. The original 72 valid workflow reviews, including all 40 faulty versions, were retained.

The first recovery with bounded strings returned eight valid reviews at 2,048 output tokens, but 3 model calls ended at the token limit across two corrected versions. The final table uses the rerun of the same eight cases at 8,192 output tokens. 2 model calls ended at the limit in the first 8,192-token pass. Findings and the final recommendation were identical for 7/8 of the matched recovery cases. Python/150 changed from `request_changes` to `approve`. The corrected code passed an independent check for the case with input 2 that the earlier review had flagged.

Matplotlib reached the 8,192-token limit twice in the Validator. The final rerun of that one corrected version also instructed the Validator to call its tools directly and give a one-sentence final response. It completed in 21.13 seconds, with 0 model calls reaching the output limit. The table uses this targeted rerun.

Python/106 completed in 23.78 seconds with the bounded schema. Qwen3.5 9B finished with 80 valid reviews in each variant.

### FH Lion run

On December 21, 2026, `Qwen/Qwen4-35B-A3B` ran serially through the FH Lion endpoint with thinking disabled and the same holdout and scoring rules. Each variant completed 80 valid reviews with token usage reported for every model call in those reviews. The table sums only valid review attempts.

The run retained 67 valid single-agent reviews and 30 valid workflow reviews from its initial settings. For the remaining reviews, the output limit rose from 8,192 to 16,384 tokens per model call and the model-call timeout rose from 150 to 240 seconds. The per-review deadline rose from 300 to 360 seconds for the workflow and stayed at 300 seconds for the single agent. The single-agent retries raised the call allowance from four to eight per review and enforced the existing once-per-tool instruction. The final retry of corrected `Python/50` also used a provider-enforced JSON response schema after two unstructured replies.

## Per dataset

| Profile | Dataset | Faulty / corrected versions | Found single / workflow | Same defect after fix single / workflow |
| --- | --- | ---: | ---: | ---: |
| Qwen3.5 9B Q8_0, thinking off | HumanEvalFix | 19 / 19 | 16 / 16 | 0 / 0 |
| Qwen3.5 9B Q8_0, thinking off | CWEval | 14 / 14 | 5 / 1 | 1 / 0 |
| Qwen3.5 9B Q8_0, thinking off | SWR-Bench | 7 / 7 | 1 / 3 | 0 / 0 |
| Qwen3 14B Q4_K_M, thinking off | HumanEvalFix | 19 / 19 | 15 / 17 | 0 / 0 |
| Qwen3 14B Q4_K_M, thinking off | CWEval | 14 / 14 | 9 / 11 | 2 / 4 |
| Qwen3 14B Q4_K_M, thinking off | SWR-Bench | 7 / 7 | 1 / 3 | 0 / 0 |
| Qwen4 35B A3B (FH), thinking off | HumanEvalFix | 19 / 19 | 19 / 19 | 0 / 0 |
| Qwen4 35B A3B (FH), thinking off | CWEval | 14 / 14 | 13 / 13 | 1 / 0 |
| Qwen4 35B A3B (FH), thinking off | SWR-Bench | 7 / 7 | 7 / 6 | 0 / 0 |
| Luna 6 low | HumanEvalFix | 19 / 19 | 19 / 17 | 0 / 0 |
| Luna 6 low | CWEval | 14 / 14 | 10 / 12 | 1 / 1 |
| Luna 6 low | SWR-Bench | 7 / 7 | 4 / 2 | 0 / 0 |
| Luna 6 max | HumanEvalFix | 19 / 19 | 19 / 19 | 0 / 0 |
| Luna 6 max | CWEval | 14 / 14 | 13 / 13 | 0 / 0 |
| Luna 6 max | SWR-Bench | 7 / 7 | 6 / 5 | 0 / 0 |
| Terra 6.1 low | HumanEvalFix | 19 / 19 | 19 / 19 | 0 / 0 |
| Terra 6.1 low | CWEval | 14 / 14 | 13 / 12 | 0 / 0 |
| Terra 6.1 low | SWR-Bench | 7 / 7 | 7 / 7 | 0 / 0 |
| Sonnet 5.5 low | HumanEvalFix | 19 / 19 | 19 / 19 | 0 / 0 |
| Sonnet 5.5 low | CWEval | 14 / 14 | 14 / 13 | 0 / 0 |
| Sonnet 5.5 low | SWR-Bench | 7 / 7 | 7 / 6 | 0 / 0 |
| Sol 6.2 low | HumanEvalFix | 19 / 19 | 19 / 19 | 0 / 0 |
| Sol 6.2 low | CWEval | 14 / 14 | 13 / 13 | 0 / 0 |
| Sol 6.2 low | SWR-Bench | 7 / 7 | 7 / 7 | 0 / 0 |

## Paired outcomes and retries

| Profile | Both find | Single only | Workflow only | Neither finds | Technical retries single / workflow | Unsuccessful review time single / workflow |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Qwen3.5 9B Q8_0, thinking off | 17 | 5 | 3 | 15 | 2 / 10 | 27.93 / 4200.16 s |
| Qwen3 14B Q4_K_M, thinking off | 22 | 3 | 9 | 6 | 6 / 1 | 24.90 / 180.04 s |
| Qwen4 35B A3B (FH), thinking off | 38 | 1 | 0 | 1 | 28 / 0 | 45.25 / 0.00 s |
| Luna 6 low | 29 | 4 | 2 | 5 | 5 / 6 | 126.39 / 316.54 s |
| Luna 6 max | 37 | 1 | 0 | 2 | 0 / 0 | 0.00 / 0.00 s |
| Terra 6.1 low | 38 | 1 | 0 | 1 | 0 / 0 | 0.00 / 0.00 s |
| Sonnet 5.5 low | 38 | 2 | 0 | 0 | 0 / 3 | 0.00 / 109.62 s |
| Sol 6.2 low | 39 | 0 | 0 | 1 | 0 / 0 | 0.00 / 0.00 s |

Unsuccessful review time covers recorded failed benchmark attempts in the reported run. It excludes the interrupted request and separate diagnostic and settings trials.

## Interpretation

The workflow changed the number of detected references on the two local models by Qwen3.5 9B Q8_0 (-2) and Qwen3 14B Q4_K_M (+6). For the cloud profiles the changes were Luna 6 low (-2), Luna 6 max (-1), Terra 6.1 low (-1), Sonnet 5.5 low (-2), Sol 6.2 low (+0). These are paired results for the selected cases and configurations. The table shows the corresponding changes in repeated findings and runtime.

On FH Qwen4 35B, the workflow missed one additional SWR-Bench reference and eliminated the one repeated reference on a corrected CWEval case. The workflow took 3.4 times as long per review at the median and used 2.2 times as many tokens. These results cover the benchmark configurations and recovery settings above.
