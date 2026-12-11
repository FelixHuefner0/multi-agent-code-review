# Architecture

This document explains how the system works, why it is built this way, and who
owns which part. Keep it short and up to date: change it in the same PR as the code.

## 1. Goal

Agents analyse a code change, discuss potential bugs, verify them with
automated tests, and produce a final, well-founded review. We measure whether
this beats a single LLM reviewer on bug benchmarks of increasing difficulty.

Guiding principle: **as simple as possible**. Every component must either meet
a course requirement or be justified by the literature below.

## 2. Workflow

```
START → prepare_review → supervisor_planner → reviewer → queue_findings
queue_findings     ─VALIDATE→ validator → check_validations
                   ─DECIDE──→ supervisor_decider            (no findings)
check_validations  ─REBUT───→ reviewer_rebuttal → queue_findings   (max. 1 round)
                   ─DECIDE──→ supervisor_decider
supervisor_decider → assemble_review → CodeReview
```

| Step | Kind | What it does |
|---|---|---|
| `prepare_review` | function | Parses the input into a `ReviewRequest`, renders the code within the context budget, resets state |
| `supervisor_planner` | LLM | Writes a short plan: what the change does, riskiest places, relevant lenses |
| `reviewer` | LLM, `output_schema=FindingList` | Reports candidate findings (correctness, security, design) |
| `queue_findings` | function | Adds findings to the ledger, sends them to the validator |
| `validator` | LLM + tools | Writes one test per finding; the tool runs it in Docker and records the verdict. The container has no network, a read-only filesystem, no capabilities, a process limit and a non-root user, because the model does write attack code (session `6df7003d`: `'; rm -rf /` sent through the shell injection under review). Untestable findings get the ruff issues at their line as evidence |
| `check_validations` | function | Disputed findings (refuted/inconclusive) go back to the reviewer once |
| `reviewer_rebuttal` | LLM, `output_schema=FindingList` | Withdraws a disputed finding or restates it more precisely |
| `supervisor_decider` | LLM, `output_schema=SupervisorDecision` | Decides on untestable findings, writes summary and recommendation |
| `assemble_review` | function | Builds the final `CodeReview` from the ledger |

The control flow is a fixed ADK 2.x `Workflow` graph. LLMs make the judgements
inside the steps; plain Python does the bookkeeping and routing. That keeps
runs reproducible and every step visible as its own span in the trace.

**Verdict rule.** A finding reproduced by a test (`confirmed`) is always
reported; a finding a test contradicts (`refuted`) is never reported, even
after the rebuttal. The supervisor only decides about `not_testable` and
`inconclusive` findings.

How a test run becomes a verdict (`classify` in `tools/validation_tools.py`):
a passing test means `refuted`; an `AssertionError`, or an exception whose
traceback runs through a reviewed file, means `confirmed`. An exception raised
only in the test script (e.g. a broken setup) means the test is broken, so the
verdict is `inconclusive`, as for syntax/import errors and timeouts. A test
verdict cannot be replaced by `mark_not_testable`.

## 3. Design decisions and their basis

| Decision | Why | Source |
|---|---|---|
| Role-based agents with a supervisor that does not review itself | Mirrors a review team; the supervisor keeps the agents on task and makes the final call | CodeAgent [1], VulTrial [2] |
| Findings are verified by **executing tests**, verdict comes from the test result, not from the LLM | LLM reviewers often reject correct code; test-based checks have far fewer false positives | [3], [4] |
| Evidence for untestable findings comes from **static analysis** (ruff with bandit rules), attached by the tool, not written by the LLM | Gives the supervisor a concrete basis for `keep_unverified`. In a real run the model copied a rule code from the prompt instead of the tool result, so the tool records it itself. Static analysis has false positives, so it never sets a verdict | Own observation, Session trace |
| Validator is told to try to **refute** findings | Adversarial, stage-gated review raises precision | Refute-or-Promote [5] |
| **At most one** rebuttal round | Multi-agent debate rarely beats self-consistency at equal cost and drifts over many rounds | [6], [7] |
| **Context isolation**: agents exchange only structured objects via state, `include_contents="none"` | Prevents one persuasive agent from swaying the others; keeps prompts small | [5] |
| Model configurable **per agent** | Heterogeneous models improve multi-agent setups; allows local/remote mixes | [6] |
| Constrained decoding for findings and the decision; tools and schema on separate agents | Structured outputs are reliable; mixing tools and `output_schema` is unreliable on non-Gemini models | Course lecture 6, ADK docs |
| `Workflow` instead of `SequentialAgent`/`LoopAgent` | Template agents are deprecated in ADK 2.x | [8] |

## 4. Course requirements

| Requirement | Where |
|---|---|
| ≥ 3 agents with own roles, prompts, tool boundaries | `agents/supervisor.py`, `agents/reviewer.py`, `agents/validator.py`; only the validator may run code |
| ≥ 3 tools | (1) `run_test` sandbox, (2) `mark_not_testable`, (3) `static_analysis` (ruff with bandit, bugbear and pyflakes rules); long-term memory search as a fourth *(P2, open)* |
| Structured outputs on a critical tool | `run_test(finding_id: str, test_code: str)` has a typed JSON schema from its signature, and its result is stored as a Pydantic `Validation`; reviewer/decider use `output_schema`. A nested Pydantic argument (`BugCheck`) was dropped: qwen3 then left out a closing brace and Ollama discarded the whole tool call |
| Short-term memory | `memory.py`: fixed state keys, findings ledger with a reducer, context budget for the code |
| Long-term memory | *(P2, open)* Postgres `DatabaseSessionService` + vector store of past findings and user preferences |
| Tracing (OpenTelemetry, tokens, latency) | *(P4, open)* Langfuse via OpenTelemetry instrumentation of ADK |

## 5. Shared interfaces (change only with the team)

- `schemas.py`: `ReviewRequest` (input), `Finding`/`FindingList` (reviewer),
  `Validation` (validator), `SupervisorDecision`, `CodeReview` (output).
- `memory.py`: state keys. Agents read state only through `{key}` placeholders.
- `runner.review(request) -> CodeReview`: the single entry point for benchmark and tests.
- `config.get_model(role, reasoning_effort=None)`: the only place that creates models.
  The validator passes `reasoning_effort="none"`: with thinking on, qwen3 often put its
  tool calls only into the thought part, so no tool ran (`MODEL_RETURNED_NO_CONTENT`).

## 6. Ownership

| Person | Owns | Next steps |
|---|---|---|
| 1 – Architecture | `agent.py`, `config.py`, `schemas.py`, `memory.py`, `runner.py`, supervisor | Keep the graph and contracts stable; review integration PRs |
| 2 – Tools & Memory | `tools/`, validator, guardrails | Long-term memory (Postgres + vector store), prompt-injection guardrails for reviewed code. Done: static-analysis tool. Re-evaluate `static_analysis` once memory search exists (ablation with/without it): `mark_not_testable` already attaches the ruff evidence, so the tool may no longer add value. Open gap: `classify` does not check that a failing test shows the *claimed* bug (a test can fail because of another bug, or crash at another line). Measure first with the line-level localisation metric; if it is frequent, compare the crash line in the reviewed file with `finding.line` (± `LINE_TOLERANCE`) and return `inconclusive` on a mismatch |
| 3 – Evaluation | reviewer, `benchmark/` | Dataset loaders, baselines, metrics (see §7) |
| 4 – Observability | `observability/`, Docker, integration tests | Langfuse tracing, token/latency reports, Dockerfile + compose, `pytest -m llm` tests |

The agent prompts in `agents/` are working baselines; their owners are free to improve them.

## 7. Benchmark proposal (owner: Person 3)

Three difficulty tiers, each mixed with **clean code** to measure false positives:

| Tier | Dataset | What it tests | Ground truth |
|---|---|---|---|
| Easy | HumanEvalFix (Python) [9] | One function, one bug | Hidden tests, bug location |
| Medium | CWEval (Python tasks) [10] | Security bugs in small functions (OWASP lens) | Functional + security tests, secure/insecure reference |
| Hard | SWR-Bench subset [11] | Real GitHub PRs with diff and repository context, incl. design issues | Issue list, LLM judge (~90 % agreement with humans) |

Baselines: single-agent reviewer with the same model; single agent with
self-consistency (k samples, majority vote) at similar token cost [6, 7].
Ablations: without validator, without rebuttal round.
Metrics: precision, recall, F1, false-positive rate on clean code, line-level
localisation, tokens, latency.

Runtime budget: one review of `examples/discount.py` (3 findings, all
validated) took about 2.5 minutes with `qwen3:14b` on an RTX 4070 Super. So a
*smoke* set (10 / 10 / 5 samples, about 1–1.5 h locally) runs before merging
changes to agents, and a *full* set (about 40 / 30 / 15, about 4–5 h, e.g.
overnight) runs for the report. Remote models via the LiteLLM proxy are faster.

## 8. References

1. *CodeAgent: Autonomous Communicative Agents for Code Review*, 2024. https://arxiv.org/abs/2402.02172
2. *Let the Trial Begin: A Mock-Court Approach to Vulnerability Detection using LLM-Based Agents* (VulTrial), 2025. https://arxiv.org/abs/2505.10961
3. Execution-backed filter for LLM code review (arXiv 2603.00539), 2026. https://arxiv.org/abs/2603.00539
4. *Multi-Agent Code Verification via Information Theory* (CodeX-Verify), 2025. https://arxiv.org/abs/2511.16708
5. *Refute-or-Promote: An Adversarial Stage-Gated Multi-Agent Review Methodology*, 2026. https://arxiv.org/abs/2604.19049
6. *Stop Overvaluing Multi-Agent Debate — We Must Rethink Evaluation and Embrace Model Heterogeneity*, 2025. https://arxiv.org/abs/2502.08788
7. *Talk Isn't Always Cheap: Understanding Failure Modes in Multi-Agent Debate*, 2025. https://arxiv.org/abs/2509.05396
8. Google ADK 2.0 release and graph workflows. https://adk.dev/2.0/ , https://adk.dev/graphs/
9. Muennighoff et al., *OctoPack: Instruction Tuning Code Large Language Models* (HumanEvalPack/HumanEvalFix), 2023. https://arxiv.org/abs/2308.07124
10. *CWEval: Outcome-driven Evaluation on Functionality and Security of LLM Code Generation*, 2025. https://arxiv.org/abs/2501.08200
11. *SWR-Bench: Benchmarking and Studying LLM-based Code Review*, 2025. https://arxiv.org/abs/2509.01494
