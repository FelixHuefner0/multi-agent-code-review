# Fixed benchmark pair splits

[The split manifest](public-pair-splits.json) records 15 development pairs and 40 held-out test pairs. Each pair identifies two versions of the same upstream task, yielding 30 development cases and 80 test cases.

| Source | Verified candidate pairs | Development pairs | Test pairs |
| --- | ---: | ---: | ---: |
| HumanEvalFix | 164 | 6 | 19 |
| CWEval | 25 | 6 | 14 |
| SWR-Bench | 19 | 3 | 7 |

## Selection

Seed `42` is applied independently to each source. The draw samples eligible pair IDs from sorted source pools. The three existing HumanEvalFix development pairs (`99`, `123`, `103`) are reserved before drawing additional pairs. The first part of each draw fills the remaining development quota, and the rest goes into the test set. Each task group appears once across both sets.

The manifest contains the sorted eligible IDs and the source revisions. It identifies each version by repository, revision, path and, when needed, a selector. This is a manifest of version locators. The benchmark can materialize those versions using the documented selectors.

## Sources and evidence

- HumanEvalFix candidates come from the pinned Python JSONL. Both published versions were parsed as Python and their source record contains the original unit tests and defect label. A `task:<id>:<field>` selector addresses one row and its `buggy_solution` or `canonical_solution` field. [Pinned OctoPack dataset](https://github.com/bigcode-project/octopack/blob/e17a8f6470264286bc6a52eb8263582083bf3bf6/evaluation/create/humaneval-x/data/python/data/humanevalpack.jsonl) · [MIT notices](HUMANEVALFIX-LICENSE.txt)
- CWEval candidates link a declared faulty reference to the implemented secure reference for the same Python task. The source definitions and their linkage were checked statically. A `function:<name>` selector addresses the corresponding declaration. The entries use `static_review`. [Pinned CWEval repository and Apache-2.0 license](https://github.com/Co1lin/CWEval/tree/e9a2a124c8c53679b6d8d27adfd2f6c40e7576d7)
- SWR-Bench candidates came from a pre-screen of non-test Python changes labeled `F.2 Logic` in scientific repositories. From up to eight eligible rows per repository in source order, 20 functional fixes were shortlisted for verification. Nineteen were verified against the annotated fix and the same changed file at the fix and its first parent. Each pair records those two commits. [Pinned SWR-Bench dataset and MIT license](https://github.com/ZZR0/SWRench/tree/67ae1d4395ac05f800d62b0e13678eadeb9fa5c7)

## Rebuild from source catalogs

Run from the repository root with the three verified catalogs available locally.

```powershell
.\.venv\Scripts\python.exe -m benchmark.pair_splits --seed 42 --catalog .python/benchmark-sources/humanevalfix-catalog.json --catalog .python/benchmark-sources/cweval-catalog.json --catalog .python/benchmark-sources/swr-catalog.json --output benchmark/data/public-pair-splits.json
```
