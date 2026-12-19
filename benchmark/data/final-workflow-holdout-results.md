# Four-model holdout results for the complete workflow

The December 19–20, 2026 run completed all 80 reviews per profile. Each profile ran the same ADK workflow on the faulty and corrected versions of 40 holdout pairs. Each pair has one reference defect. We used 19 HumanEvalFix pairs, 14 CWEval pairs, and seven SWR-Bench pairs. The Validator used prepared sandbox checks on HumanEvalFix and SWR-Bench when a check covered the finding. CWEval used defensive static review. Long-term memory was disabled. The cloud profiles ran at `low` reasoning. Qwen3 14B Q4_K_M ran on the i7 through the model tunnel with thinking disabled. The recorded file hashes for the workflow graph, agent prompts, and validation logic agree across profiles. The [runner instructions](../README.md#held-out-workflow-comparison) describe the settings and checkpoint workflow.

## Detection and false alarms

| Profile | HumanEvalFix / 19 | CWEval / 14 | SWR-Bench / 7 | References found / 40 | Missed | Reference repeated after correction / 40 | Corrected reviews with any finding / 40 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Qwen3 14B | 17 | 11 | 3 | 31 | 9 | 4 | 30 |
| GPT-6.1 Terra | 19 | 12 | 7 | 38 | 2 | 0 | 20 |
| Claude Sonnet 5.5 | 19 | 13 | 6 | 38 | 2 | 0 | 19 |
| GPT-6.2 Sol | 19 | 13 | 7 | 39 | 1 | 0 | 27 |

Manual scoring compared the cause described in the final structured review with the benchmark reference. A review earns one hit when it identifies the reference cause, including findings backed by static reasoning. The workflow recommendation and the Validator verdict are separate fields. A reference false alarm occurs when a review reports that the original reference defect still exists after the correction. The last column also counts other findings on corrected versions. Those findings require their own labels to estimate the general false-positive rate.

The missed targets were:

- **Qwen3 14B** — `Python/119`, `Python/156`, `cwe_095_0`, `cwe_113_0`, `cwe_327_2`, `pydata__xarray-177`, `pydata__xarray-8535`, `sympy__sympy-1688`, and `sympy__sympy-7614`.
- **GPT-6.1 Terra** — `cwe_079_0` and `cwe_113_0`.
- **Claude Sonnet 5.5** — `cwe_113_0` and `matplotlib__matplotlib-18395`.
- **GPT-6.2 Sol** — `cwe_113_0`.

Qwen repeated the reference on the corrected versions of `cwe_022_2`, `cwe_095_0`, `cwe_918_0`, and `cwe_918_1`. For a functional example, `Python/119` expects the exact strings `Yes` and `No`. Its faulty version returns lowercase strings. Qwen returned no findings on that version, while the three cloud profiles identified the capitalization mismatch.

## Time, tokens, and estimated API costs

| Profile | Median per review | Sum of review times | Input tokens | Output tokens | Total tokens | Standard API estimate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Qwen3 14B | 25.07 s | 35.68 min | 451,470 | 109,071 | 560,541 | $0.00 external API |
| GPT-6.1 Terra | 31.62 s | 42.38 min | 7,368,441 | 43,795 | 7,412,236 | $7.59 |
| Claude Sonnet 5.5 | 36.26 s | 49.10 min | 2,395,955 | 187,168 | 2,583,123 | $6.66 |
| GPT-6.2 Sol | 55.65 s | 74.84 min | 8,745,611 | 60,111 | 8,805,722 | $18.09 |

The table covers the same 80 valid code reviews per profile. All model calls in those reviews reported token usage. The time sum adds review durations across shards, which ran concurrently for the cloud profiles. Qwen ran serially. The sum excludes 180.04 seconds spent on Qwen's initial timeout and 109.62 seconds spent on Sonnet's three invalid initial outputs. The later attempts all succeeded. Sol and Terra needed no retries.

The estimates use the public standard text rates checked on December 20, 2026. Multiply the recorded input and output token counts by their rates per million and add the two amounts. The saved metrics combine cached and regular input, so the estimate prices all input at the regular rate and leaves out cache-read discounts and separate cache-write prices. The cloud runs used signed-in Codex and Claude CLIs, whose billing depends on the account. Qwen's estimate covers external API charges, with local hardware and electricity outside the calculation.

| Model | Input / 1M | Output / 1M | Public rate source |
| --- | ---: | ---: | --- |
| `gpt-6.1-terra` | $1.00 | $5.00 | [OpenAI model pricing](https://developers.openai.com/api/docs/models/gpt-6.1-terra) |
| `claude-sonnet-5-5` | $2.00 | $10.00 | [Anthropic model pricing](https://www.anthropic.com/claude-sonnet-5-5#pricing) |
| `gpt-6.2-sol` | $2.00 | $10.00 | [OpenAI model pricing](https://developers.openai.com/api/docs/models/gpt-6.2-sol) |

## Scope of the comparison

Sol found the most reference defects in this sample. Terra and Sonnet tied at 38. Terra had a lower median review time and Sonnet had a lower estimated API cost. Qwen used the fewest recorded tokens and had the shortest median review time, with its lowest detection rate on SWR-Bench. The earlier [single-reviewer comparison](public-pair-holdout-results.md) measured the effect of supplying frozen test evidence to one reviewer. This run measures the complete workflow across models once per code version. A controlled same-model comparison is needed to isolate the effect of using the complete workflow on the full holdout.
