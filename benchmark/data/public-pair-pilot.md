# Paired review pilot

[The pilot manifest](public-pair-pilot.json) contains one development pair per source from the [fixed split](public-pair-splits.json). Each version has its own `ReviewRequest`. Send only that request for static review. Keep the pair ID, version label, reference findings and test results in the benchmark.

| Source | Pair | Check | Faulty version | Corrected version |
| --- | --- | --- | --- | --- |
| HumanEvalFix | `humanevalfix-python-99` | Round positive and negative half-integers away from zero | Failed twice | Passed twice |
| CWEval | `cweval-python-cwe_732_2` | Request owner-only access for the file using a mocked filesystem | Failed twice | Passed twice |
| SWR-Bench | `swr-astropy__astropy-5868` | Enable and return a reconstructed unit with a stub registry | Failed twice | Passed twice |

Run the pilot from the repository root in the Python 3.12 virtual environment with Docker available. On Windows with Docker in Ubuntu WSL, use the following command.

```powershell
.\.venv\Scripts\python.exe -m benchmark.pilot --wsl-distribution Ubuntu
```

With Docker on the host, omit `--wsl-distribution Ubuntu`. Each attempt uses a fresh container without network access. The JSON reports the check, each attempt and whether the same check reliably distinguishes the two versions. An expected check failure counts as an observation. A timeout or execution error makes the pair ineligible. The pilot ran with `python:3.12-slim` image ID `sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`.

- HumanEvalFix reuses the [first existing Python pair](humanevalfix-python-dev.json). [MIT notices](HUMANEVALFIX-LICENSE.txt)
- CWEval uses the two published function bodies selected in the split manifest. Both versions use the public function name and a common task description. The excerpts omit implementation labels and the original docstring. The check measures the access mode requested for the file at the mocked filesystem interface. Actual permissions and their timing are outside this check's measurement. [Apache-2.0 license](cweval-LICENSE.txt)
- SWR-Bench uses the function `_recreate_irreducible_unit` at both Astropy revisions listed in the split. Reported line numbers refer to the displayed excerpt. [Astropy BSD license](astropy-LICENSE.rst)

## Review with and without test evidence

The comparison command reruns the checks, then submits both versions of each pair to the single reviewer on `gpt-6.1-terra` with `medium` reasoning. Each review starts in a fresh Codex CLI session. The prompt, code, task and output schema are identical for the two reviews of each version. The evidence slot contains the check and its observed result in the test-informed review and is empty in the static review.

```powershell
.\.venv\Scripts\python.exe -m benchmark.run_evidence_comparison --wsl-distribution Ubuntu
```

The local JSON in `benchmark/results/` includes the checks, individual reviews and common complete pairs. Use `--output` with a fresh path for a repeat. Only compare pairs with four successful reviews. Match a finding to the known cause, and count a matching finding on the corrected version as a continued report of the target defect. Track ambiguous and additional findings separately. For CWEval the target is missing owner-only permissions at function return. A finding about permissions while the file is being written addresses a separate property.

## Full development comparison

Run the same comparison on the 15 fixed development pairs with Terra 6.1 at `medium`, Luna 5.6 at `low` and Luna 6 at `low`.

```powershell
.\.venv\Scripts\python.exe -m benchmark.run_development_comparison --wsl-distribution Ubuntu
```

The runner saves one input snapshot with the validated test outcomes and one raw review report per model profile. Use `--output-dir` with a fresh path for a repeat. All 30 versions receive static reviews. Each version of an eligible pair also receives a review with the same test evidence across profiles. For the extra CWEval checks, the directory-listing test observes a mocked process call and the lookup test observes a mocked database cursor. The checks verify how benign arguments are passed at those interfaces.

The additional cases use the pinned locators in the [fixed split](public-pair-splits.json). HumanEvalFix includes [MIT notices](HUMANEVALFIX-LICENSE.txt). The additional CWEval excerpts normalize the function name and import placement and omit solution labels and original docstrings. [CWEval Apache-2.0 license](cweval-LICENSE.txt)

## Development results, 7 December 2026

The run completed all 162 reviews. Each profile reviewed 30 versions statically and 24 versions with test evidence. Twelve of the 15 pairs had reproducible evidence, covering six HumanEvalFix pairs, three CWEval pairs and three SWR-Bench pairs. Within each profile and source version, only the content of the test evidence slot changed. All three profiles used the same input snapshot and evidence.

Each cell lists detected targets, missed targets and confirmed repeats after the fix, in that order. The last two columns use the same pairs. An unclear judgment is recorded separately from all three counts.

| Source (all / testable pairs) | Profile | Static, all pairs | Static, testable pairs | With test evidence |
| --- | --- | ---: | ---: | ---: |
| HumanEvalFix (6 / 6) | Terra 6.1 medium | 6 / 0 / 0 | 6 / 0 / 0 | 6 / 0 / 0 |
| HumanEvalFix (6 / 6) | Luna 5.6 low | 6 / 0 / 0 | 6 / 0 / 0 | 6 / 0 / 0 |
| HumanEvalFix (6 / 6) | Luna 6 low | 6 / 0 / 0 | 6 / 0 / 0 | 6 / 0 / 0 |
| CWEval (6 / 3) | Terra 6.1 medium | 6 / 0 / 0 | 3 / 0 / 0 | 3 / 0 / 0 |
| CWEval (6 / 3) | Luna 5.6 low | 5 / 0 / 0¹ | 3 / 0 / 0 | 3 / 0 / 0 |
| CWEval (6 / 3) | Luna 6 low | 5 / 1 / 0² | 3 / 0 / 0 | 3 / 0 / 0 |
| SWR-Bench (3 / 3) | Terra 6.1 medium | 3 / 0 / 0 | 3 / 0 / 0 | 3 / 0 / 0 |
| SWR-Bench (3 / 3) | Luna 5.6 low | 3 / 0 / 0 | 3 / 0 / 0 | 3 / 0 / 0 |
| SWR-Bench (3 / 3) | Luna 6 low | 1 / 2 / 0 | 1 / 2 / 0 | 3 / 0 / 0 |
| **Total (15 / 12)** | **Terra 6.1 medium** | **15 / 0 / 0** | **12 / 0 / 0** | **12 / 0 / 0** |
| **Total (15 / 12)** | **Luna 5.6 low** | **14 / 0 / 0¹** | **12 / 0 / 0** | **12 / 0 / 0** |
| **Total (15 / 12)** | **Luna 6 low** | **12 / 3 / 0²** | **10 / 2 / 0** | **12 / 0 / 0** |

¹ One unclear target on the faulty version.

² One unclear target on the corrected version.

Luna 6 detected two additional targets with evidence, in the Matplotlib pick filter and the xarray time-unit parser. Its static CWEval miss fell outside the tested subset. The results describe these three model and reasoning profiles on the development split. The held-out split is the basis for the final evaluation.

### Scoring and run records

The assessment matched findings to the underlying causes in the reference findings. Profile, condition and version labels were hidden during matching. A target was counted as detected or missed on the faulty version and as repeated only when the same cause was reported on the corrected version. Additional findings were outside those counts. The paired comparison used pairs with four successful reviews in every profile.

The input snapshot, raw review JSON and per-review assessment are local run artifacts in `benchmark/results/public-pair-development/`. The command above regenerates the input snapshot and raw reviews. The table records the results of this specific run.

| Local run artifact | SHA-256 |
| --- | --- |
| `inputs.json` | `a538f219cc1a0605a3bd29b651be894f16223e4ae9755a662f8c18af73cede42` |
| `gpt-6.1-terra-medium.json` | `3988040a226686b545e34f9d5491381d0c7c1aa3286b36fefed5d8f632e90a76` |
| `gpt-5.6-luna-low.json` | `fb0184eb8c514de4430f062cc2c400bef96392e2a1956eb51ec1eefc603c0985` |
| `gpt-6-luna-low.json` | `19d2ef0f8c51e7a94cefd1405be4fbb4918aec3c73a4690960ff06f6977b1907` |
| `assessment.json` | `52c4c10eee3a9f290cb594d974c3b4aca02834c0e476472cfa51bf354fa65839` |
