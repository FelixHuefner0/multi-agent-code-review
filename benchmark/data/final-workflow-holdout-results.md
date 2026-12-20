# Holdout results for the complete workflow

The December 19–20, 2026 comparison completed 80 reviews for each of six profiles. Each profile ran the same ADK workflow on the faulty and corrected versions of 40 holdout pairs. Each pair has one reference defect. We used 19 HumanEvalFix pairs, 14 CWEval pairs, and seven SWR-Bench pairs. The Validator used prepared sandbox checks on HumanEvalFix and SWR-Bench when a check covered the finding. CWEval used defensive static review. Long-term memory was disabled. Terra, Sol and Sonnet ran at `low`. The two GPT-6 Luna profiles differed in reasoning effort (`low` and `max`). Qwen3 14B Q4_K_M ran on the i7 with thinking disabled. The recorded file hashes for the workflow graph, agent prompts, and validation logic agree across profiles. The [runner instructions](../README.md#held-out-workflow-comparison) describe the settings and checkpoint workflow.

## Detection and false alarms

| Profile | HumanEvalFix / 19 | CWEval / 14 | SWR-Bench / 7 | References found / 40 | Missed | Reference repeated after correction / 40 | Corrected reviews with any finding / 40 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Qwen3 14B | 17 | 11 | 3 | 31 | 9 | 4 | 30 |
| GPT-6.1 Terra | 19 | 12 | 7 | 38 | 2 | 0 | 20 |
| Claude Sonnet 5.5 | 19 | 13 | 6 | 38 | 2 | 0 | 19 |
| GPT-6.2 Sol | 19 | 13 | 7 | 39 | 1 | 0 | 27 |
| GPT-6 Luna `low` | 17 | 13 | 3 | 33 | 7 | 0 | 9 |
| GPT-6 Luna `max` | 19 | 13 | 5 | 37 | 3 | 0 | 20 |

Manual scoring compared the cause described in the final structured review with the benchmark reference. A review earns one hit when it identifies the reference cause, including findings backed by static reasoning. The workflow recommendation and the Validator verdict are separate fields. A reference false alarm occurs when a review reports that the original reference defect still exists after the correction. The last column also counts other findings on corrected versions. Those findings require their own labels to estimate the general false-positive rate.

The missed targets were:

- **Qwen3 14B** — `Python/119`, `Python/156`, `cwe_095_0`, `cwe_113_0`, `cwe_327_2`, `pydata__xarray-177`, `pydata__xarray-8535`, `sympy__sympy-1688`, and `sympy__sympy-7614`.
- **GPT-6.1 Terra** — `cwe_079_0` and `cwe_113_0`.
- **Claude Sonnet 5.5** — `cwe_113_0` and `matplotlib__matplotlib-18395`.
- **GPT-6.2 Sol** — `cwe_113_0`.
- **GPT-6 Luna `low`** — `Python/119`, `Python/151`, `cwe_113_0`, `matplotlib__matplotlib-1294`, `matplotlib__matplotlib-18395`, `scikit-learn__scikit-learn-12155`, and `sympy__sympy-1688`.
- **GPT-6 Luna `max`** — `cwe_113_0`, `matplotlib__matplotlib-18395`, and `sympy__sympy-1688`.

Qwen repeated the reference on the corrected versions of `cwe_022_2`, `cwe_095_0`, `cwe_918_0`, and `cwe_918_1`. For a functional example, `Python/119` expects the exact strings `Yes` and `No`. Its faulty version returns lowercase strings. Qwen and Luna `low` returned no findings on that version. Terra, Sonnet, Sol and Luna `max` identified the capitalization mismatch.

## Time, tokens, and estimated API costs

| Profile | Median per review | Sum of review times | Input tokens | Output tokens | Total tokens | Standard API estimate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Qwen3 14B | 25.07 s | 35.68 min | 451,470 | 109,071 | 560,541 | — |
| GPT-6.1 Terra | 31.62 s | 42.38 min | 7,368,441 | 43,795 | 7,412,236 | $7.59 |
| Claude Sonnet 5.5 | 36.26 s | 49.10 min | 2,395,955 | 187,168 | 2,583,123 | $6.66 |
| GPT-6.2 Sol | 55.65 s | 74.84 min | 8,745,611 | 60,111 | 8,805,722 | $18.09 |
| GPT-6 Luna `low` | 40.00 s | 56.48 min | 8,893,882 | 52,623 | 8,946,505 | $0.92 |
| GPT-6 Luna `max` | 66.84 s | 96.56 min | 7,627,891 | 188,565 | 7,816,456 | $0.86 |

The table covers the same 80 valid code reviews per profile. All model calls in those reviews reported token usage. The time sum adds review durations across concurrent cloud shards. Qwen ran serially. Qwen recovered from one timeout (180.04 s), and Sonnet recovered from three invalid outputs (109.62 s total). Luna `low` recovered from three initial invalid outputs. `Python/150` timed out at 900 seconds on its second attempt and succeeded on a targeted third attempt. Luna `low` spent 1,018.90 seconds on four unsuccessful attempts. Sol, Terra and Luna `max` completed without retries. The table covers successful attempts, with retry overhead reported here separately.

The estimates use the public standard text rates checked on December 20, 2026. Multiply the recorded input and output token counts by their rates per million and add the two amounts. The saved metrics combine cached and regular input, so the estimate prices all input at the regular rate and leaves out cache-read discounts and separate cache-write prices. The cloud runs used signed-in Codex and Claude CLIs, whose billing depends on the account. The cost column has no value for local Qwen because hardware and electricity costs were not measured.

| Model | Input / 1M | Output / 1M | Public rate source |
| --- | ---: | ---: | --- |
| `gpt-6.1-terra` | $1.00 | $5.00 | [OpenAI model pricing](https://developers.openai.com/api/docs/models/gpt-6.1-terra) |
| `claude-sonnet-5-5` | $2.00 | $10.00 | [Anthropic model pricing](https://www.anthropic.com/claude-sonnet-5-5#pricing) |
| `gpt-6.2-sol` | $2.00 | $10.00 | [OpenAI model pricing](https://developers.openai.com/api/docs/models/gpt-6.2-sol) |
| `gpt-6-luna` | $0.10 | $0.50 | [OpenAI model pricing](https://developers.openai.com/api/docs/models/gpt-6-luna) |

## Scope of the comparison

Sol found the most reference defects in this sample. Terra and Sonnet tied at 38, with Terra faster and Sonnet cheaper at the estimated standard rates. Luna `max` found four more defects than `low`, two in HumanEvalFix and two in SWR-Bench. The median review took 26.84 seconds longer at `max`. Luna `max` recorded fewer input tokens in this run, yielding a slightly lower API estimate despite using more output tokens. Qwen used the fewest recorded tokens and had the shortest median review time, with its lowest detection rate on SWR-Bench. The [single-reviewer evidence experiment](public-pair-holdout-results.md) measures the effect of supplying frozen test evidence. The [paired single-agent and workflow comparison](single-agent-workflow-results.md) measures both review approaches on the same faulty versions with the same model profile.
