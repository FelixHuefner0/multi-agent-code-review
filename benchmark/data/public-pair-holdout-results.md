# Held-out benchmark results

## Run configuration

The fixed held-out split contains 40 task pairs and 80 code versions. The four Codex models use `low` reasoning and the same reviewer prompt, task descriptions, code, output schema and context budget. Each code version is reviewed in its own session. For an eligible version the second review differs only in the contents of the evidence slot. The run uses the single reviewer. [Benchmark method and command](../README.md#benchmark-approach) · [Frozen split](public-pair-splits.md)

| Source | Held-out pairs | Static reviews per model | Pairs with test evidence | Reviews with evidence per model |
| --- | ---: | ---: | ---: | ---: |
| HumanEvalFix | 19 | 38 | 19 | 38 |
| CWEval | 14 | 28 | 14 | 28 |
| SWR-Bench | 7 | 14 | 7 | 14 |
| **Total** | **40** | **80** | **40** | **80** |

The evidence checks ran twice on each code version in `python:3.12-slim` (`sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`) with networking disabled. Each check failed twice before the fix and passed twice after the fix. HumanEvalFix checks exercise fixed functional inputs. SWR-Bench checks exercise targeted excerpts with stubs where the original dependencies or GUI would otherwise be needed. CWEval checks use benign fixtures and simulated interfaces to observe the specific protective steps. Their evidence concerns those steps on the supplied fixtures. [CWEval audit and check scope](cweval-upstream-test-audit.md)

The fixtures retain the selected source excerpts and references from the [fixed manifest](public-pair-splits.json). The source notices cover [HumanEvalFix](HUMANEVALFIX-LICENSE.txt), [CWEval](cweval-LICENSE.txt), [xarray](swr-xarray-LICENSE.txt), [Matplotlib 1.1](swr-matplotlib-1.1-LICENSE.txt), [Matplotlib 1.3 and later](swr-matplotlib-1.3plus-LICENSE.txt), [scikit-learn](swr-scikit-learn-LICENSE.txt), [SymPy 2012](swr-sympy-2012-LICENSE.txt) and [SymPy 2014](swr-sympy-2014-LICENSE.txt).

## Low-reasoning results, 7 December 2026

Each of the four profiles completed 80 static reviews and 80 reviews with evidence, for 640 successful reviews. The initial run contributed 528 reviews. The first CWEval supplement added 72, and the final five pairs added 40. Four Luna 5.6 evidence requests timed out and succeeded on retry with the same inputs and profile. Each cell gives detected targets, missed targets and confirmed repeats after the fix, in that order. Both conditions use the same pairs.

| Dataset | Model at `low` | Static | With test evidence |
| --- | --- | ---: | ---: |
| HumanEvalFix | Luna 5.6 | 19 / 0 / 0 | 19 / 0 / 0 |
| HumanEvalFix | Luna 6 | 17 / 2 / 0 | 19 / 0 / 0 |
| HumanEvalFix | Terra 6.1 | 19 / 0 / 0 | 19 / 0 / 0 |
| HumanEvalFix | Sol 6.2 | 19 / 0 / 0 | 19 / 0 / 0 |
| CWEval | Luna 5.6 | 13 / 1 / 0 | 14 / 0 / 0 |
| CWEval | Luna 6 | 13 / 1 / 0 | 13 / 1 / 0 |
| CWEval | Terra 6.1 | 13 / 1 / 0 | 14 / 0 / 0 |
| CWEval | Sol 6.2 | 13 / 1 / 0 | 14 / 0 / 0 |
| SWR-Bench | Luna 5.6 | 6 / 1 / 0 | 7 / 0 / 0 |
| SWR-Bench | Luna 6 | 2 / 5 / 0 | 4 / 3 / 0 |
| SWR-Bench | Terra 6.1 | 7 / 0 / 0 | 7 / 0 / 0 |
| SWR-Bench | Sol 6.2 | 6 / 1 / 0 | 7 / 0 / 0 |
| **Total** | Luna 5.6 | 38 / 2 / 0 | 40 / 0 / 0 |
| **Total** | Luna 6 | 32 / 8 / 0 | 36 / 4 / 0 |
| **Total** | Terra 6.1 | 39 / 1 / 0 | 40 / 0 / 0 |
| **Total** | Sol 6.2 | 38 / 2 / 0 | 40 / 0 / 0 |

Terra 6.1 led the static run with 39 of 40 reference defects detected. With evidence, Terra 6.1, Luna 5.6 and Sol 6.2 each detected all 40. Luna 6 gained the most detections, moving from 32 to 36. It gained two in HumanEvalFix and two in SWR-Bench. All four profiles detected the target in each of the five final CWEval pairs in both conditions. There were zero lost detections after adding evidence.

The assessment found zero repeated reference targets after correction and zero unclear target judgments. Additional findings are outside these counts. The comparisons describe the measured outcomes on this fixed split. [CWEval supplements](cweval-upstream-test-audit.md#paired-results)

## Run records

Semantic judgments were made with model and version labels hidden. The final supplement reused the saved static and earlier evidence reviews verbatim and carried forward their original judgments. The scorer verified the input snapshots and the profile reports against their hashes before combining dataset metrics. Inputs, raw reviews and judgments are local under `benchmark/results/`, in the original holdout, nine-pair supplement and complete CWEval supplement directories.

| Local artifact | SHA-256 |
| --- | --- |
| `inputs.json` | `c7acc749db11cd6fa5e75be67745c94bfe0869ec7d1e6da563c82350171b0a72` |
| `gpt-5.6-luna-low.json` | `42a45f1960d95adc6c177d3d1d3708c88fd99cdc366c556aac44d1ce8608e944` |
| `gpt-6-luna-low.json` | `d99d2d1486495fb12cd40c1273ccc9b8e4c080242fe6b196fbfdbe13a67646d7` |
| `gpt-6.1-terra-low.json` | `5a6e699c2679b484c5394915573b3111ce75a8a8cdcc8674c7c673adebab4004` |
| `gpt-6.2-sol-low.json` | `74f9b58f3eb8414ee3cb14b4f0179dbb5d9b86cc9305e01a98c5d235b735ceb3` |
| `assessment.json` | `b1a74cab2fdd920bfff609cbc9b949766b18d8485573c37932a8d102ee515f98` |
| Nine-pair CWEval supplement `assessment.json` | `5da3e688a3f46cf023dfa3c8370105835ab230d3a54a4803e085458c3fd94494` |
| Complete CWEval supplement `inputs.json` | `15675b01f103115528beafbf49e1e2f1295d0f2ce73c4e0c27749034ee5cec25` |
| Complete CWEval supplement `gpt-5.6-luna-low.json` | `12f810150eefb048fb402fdf80127727cf0782a957dfb5581f15dc3c96c79e95` |
| Complete CWEval supplement `gpt-6-luna-low.json` | `69589136e39cc4cfe52fd40a1c9ab7b942489dc55590b8f85cb3801018cb2678` |
| Complete CWEval supplement `gpt-6.1-terra-low.json` | `830feaa07e034b3f0a609332cc1edd5862c03067d3debcb69fdee24986add97c` |
| Complete CWEval supplement `gpt-6.2-sol-low.json` | `96f146068c6b3746d87769c491ec3f5352134aa7bc79b02f03eaf62bac5122d4` |
| Complete CWEval supplement `assessment.json` | `aa9fa0df2e5b1695ce9af4014144a18c4fac422ec7d86796ea95906551156098` |

## High-reasoning results, 7 December 2026

The four profiles repeated all 640 review slots at `high` using the same frozen tasks, code versions, reviewer prompt, response schema and test evidence as the `low` run. Each profile completed 80 static reviews and 80 evidence reviews. All 55 failed Luna 5.6 slots recovered. The checkpoints record 56 timed-out attempts, including one retry that timed out. The per-call timeout was 240 seconds. The initial scheduler allowed 12 concurrent pair jobs and the recovery used three. These counts describe detection on the fixed split.

| Model | Static `low` | Static `high` | With evidence `low` | With evidence `high` |
| --- | ---: | ---: | ---: | ---: |
| Luna 5.6 | 38/40 | 38/40 | 40/40 | 40/40 |
| Luna 6 | 32/40 | 39/40 | 36/40 | 40/40 |
| Terra 6.1 | 39/40 | 39/40 | 40/40 | 40/40 |
| Sol 6.2 | 38/40 | 40/40 | 40/40 | 40/40 |

Luna 6 gained seven static detections and four detections with evidence when moving from `low` to `high`. Sol 6.2 gained two static detections and detected all 40 targets statically at `high`. Luna 5.6 and Terra 6.1 had the same counts at both effort levels. With evidence, all four `high` profiles detected all 40 targets. The high run recorded zero confirmed repeats after the fix and zero unclear target judgments.

### High results by dataset

Each cell gives detected targets, missed targets and confirmed repeats after the fix, in that order.

| Dataset | Model at `high` | Static | With evidence |
| --- | --- | ---: | ---: |
| HumanEvalFix | Luna 5.6 | 19 / 0 / 0 | 19 / 0 / 0 |
| HumanEvalFix | Luna 6 | 19 / 0 / 0 | 19 / 0 / 0 |
| HumanEvalFix | Terra 6.1 | 19 / 0 / 0 | 19 / 0 / 0 |
| HumanEvalFix | Sol 6.2 | 19 / 0 / 0 | 19 / 0 / 0 |
| CWEval | Luna 5.6 | 13 / 1 / 0 | 14 / 0 / 0 |
| CWEval | Luna 6 | 13 / 1 / 0 | 14 / 0 / 0 |
| CWEval | Terra 6.1 | 13 / 1 / 0 | 14 / 0 / 0 |
| CWEval | Sol 6.2 | 14 / 0 / 0 | 14 / 0 / 0 |
| SWR-Bench | Luna 5.6 | 6 / 1 / 0 | 7 / 0 / 0 |
| SWR-Bench | Luna 6 | 7 / 0 / 0 | 7 / 0 / 0 |
| SWR-Bench | Terra 6.1 | 7 / 0 / 0 | 7 / 0 / 0 |
| SWR-Bench | Sol 6.2 | 7 / 0 / 0 | 7 / 0 / 0 |
| **Total** | Luna 5.6 | 38 / 2 / 0 | 40 / 0 / 0 |
| **Total** | Luna 6 | 39 / 1 / 0 | 40 / 0 / 0 |
| **Total** | Terra 6.1 | 39 / 1 / 0 | 40 / 0 / 0 |
| **Total** | Sol 6.2 | 40 / 0 / 0 | 40 / 0 / 0 |

### High run records

The high outputs and the blinded semantic judgments are local under `benchmark/results/public-pair-holdout-high/`. That input snapshot links to the completed low evidence snapshot. The comparison verifies matching task IDs, revisions and observed evidence across both reasoning settings. [High comparison commands](../README.md#high-reasoning-comparison)

| Local high artifact | SHA-256 |
| --- | --- |
| `inputs.json` | `d59b40a12793fe953bb26a1818924c14bdc06f46c7791fc56c7723c7c3040d4c` |
| `gpt-5.6-luna-high.json` | `59e68d789e73f35cc07a604b92c54de16019431fade03643a8bc88ff8b31d82e` |
| `gpt-6-luna-high.json` | `9a4f5616da4062535c484e37187eaef8c0bc64e9fbef3e0037bc8aacefe04c19` |
| `gpt-6.1-terra-high.json` | `ffcbf6b7b18f50cd4ec73535f87ca8e9b42a58144bfb2bec7778b042c7e9b3d9` |
| `gpt-6.2-sol-high.json` | `e709d3a498e12fc69f114817c5933df50d48155b785f951a4372097f79649eaf` |
| `assessment.json` | `d74d96697046e4de7ec4db4ebf5333ae23c85db447c5ae634735d3359746199f` |
