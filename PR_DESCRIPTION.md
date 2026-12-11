# Validator: static analysis evidence, safer verdicts, reliable tool calls with qwen3

Person 2 (Tools & Memory, validator).

## Summary

- **Static analysis (ruff) as evidence for untestable findings.** A new tool,
  `static_analysis`, runs ruff with the bandit (S), bugbear (B) and pyflakes (F) rules.
  `mark_not_testable` attaches the ruff issues at the finding's line to the evidence on its
  own, so the LLM cannot invent or miscopy issue codes. Static analysis never sets a verdict.
- **`classify` tells a broken test apart from a real bug.** It reads the traceback. An exception
  raised only in the test script, for example a broken test setup or a wrong call, now gives
  `inconclusive` instead of `confirmed`. An `AssertionError`, or an exception raised inside a
  reviewed file, still gives `confirmed`.
- **A test verdict cannot be overwritten.** `mark_not_testable` refuses to replace a verdict
  that came from `run_test`.
- **Tool calls with qwen3 work reliably.** Two causes of `MODEL_RETURNED_NO_CONTENT` are fixed:
  - Thinking is off for the validator (`reasoning_effort="none"`). Before, decisions or tool
    calls ended up only in the thought part and no tool ran.
  - `run_test` takes flat arguments (`finding_id`, `test_code`) instead of the nested `BugCheck`
    model. With the nesting, qwen3 left out a closing brace, Ollama could not parse the tool
    call and discarded the whole answer. The raw model output confirmed this: three times
    invalid JSON before the change, five times valid JSON after it.
- **Sandbox.** The new module `tools/workspace.py` writes the reviewed files and blocks path
  traversal; the sandbox and the static analysis both use it. `docker run --quiet` keeps pull
  progress out of the test output.

## Changes to a shared interface (please review, Person 1)

- `config.get_model(role, reasoning_effort=None)` has a new optional parameter. It is
  backwards compatible: without it, nothing changes for the supervisor or the reviewer.

## Course requirement "structured outputs on a critical tool"

`run_test` no longer takes a Pydantic model as its argument. The requirement is still met: the
tools have typed JSON schemas from their signatures, results are stored as Pydantic
`Validation` objects, and the reviewer and decider use `output_schema`. The reasoning is in
`docs/architecture.md` §4. Please say so if the grading expects a Pydantic argument
specifically.

## Docs

`docs/architecture.md`: the validator row (§2), how a test run becomes a verdict, a new
decision on static analysis evidence (§3), the tool list and structured outputs (§4),
`get_model` (§5), and next steps for P2 (§6). §6 also records an open gap: `classify` does not
check that a failing test shows the claimed bug.

## Test plan

- [x] `pytest`: 40 passed. New tests cover ruff, `static_analysis`, `mark_not_testable`
  evidence and its guard, the verdict table with real tracebacks (also Windows paths and the
  `test_stats.py`/`stats.py` lookalike), `reasoning_effort`, flat tool arguments, and an
  end-to-end workflow test showing that ruff evidence reaches the review.
- [ ] `ruff check .`: one I001 left in `validator.py` (two blank lines after the imports).
  Fix it with `ruff check --fix .`.
- [x] Real runs with qwen3:14b on Ollama with the web UI (sessions `6df7003d`, `efecb5a5`):
  no `MODEL_RETURNED_NO_CONTENT`, the validator calls its tools in every run, a reviewer false
  positive was refuted, and both planted bugs in `apply_discount` were confirmed.

## Known issues / follow-ups

- The tests the model writes are sometimes inverted, i.e. they pass when the bug exists (F1 in
  `6df7003d`), or they confirm a finding for the wrong reason (F2).
- Sandbox hardening: in `6df7003d` the model wrote a test that sends `'; rm -rf /` through the
  shell injection under review. It is contained by Docker (no network, read-only mount,
  container removed afterwards), but the container runs as root with a writable filesystem.
  Next step: `--read-only`, `--user`, `--cap-drop ALL`, `--pids-limit`.
- The reviewer reports duplicate findings (Person 3).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
