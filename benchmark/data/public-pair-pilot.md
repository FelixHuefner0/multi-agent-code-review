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
