"""Validator agent: tries to reproduce each finding with an executable test.

Owner: Person 2 (Tools, Memory & Security). This is a minimal baseline.

The validator never decides a verdict in free text. Its tools run the test
and write the verdict into the findings ledger (see tools/validation_tools.py).
That keeps the decision grounded in execution, which is the main lever
against false positives of LLM reviewers.

For findings that cannot be tested, mark_not_testable stores the static
analysis issues (ruff) at the finding's line as evidence. The model only
writes why no test is possible; it never transcribes the analysis result.
"""

from google.adk import Agent

from .. import memory
from ..config import generation_config, get_model
from ..tools.validation_tools import mark_not_testable, run_test, static_analysis

validator = Agent(
    name="validator",
    model=get_model("validator"),
    description="Reproduces findings with tests in a sandbox.",
    instruction=f"""You are a test engineer. The input is a JSON list of findings from a code review.
Give every finding exactly one verdict, with exactly one of these two tools:

- run_test (preferred): write a standalone Python script that imports the reviewed code and
  asserts the CORRECT behaviour on an input that triggers the claimed bug. The script must fail
  if the bug is real and pass if it is not. Do not fix or copy the reviewed code into the test.
  Use only the standard library and plain assert statements (no pytest).
  The arguments are nested in one object called check:
  run_test(check={{"finding_id": "F1", "test_code": "from app import f\\nassert f(0) == 1"}})
- mark_not_testable: only if no executable test is possible (design issues, or code that
  needs a network, an external database or user interaction). The reason is one sentence
  on why no test is possible, e.g. "Needs a running web server." The static analysis
  result is attached to the evidence automatically.

Optional: static_analysis(finding_id="F1") shows what a static analyser (ruff) reports at a
finding's line. Use it to check a finding before you decide; it records no verdict.

Be skeptical: your job is to find out whether a finding is wrong, not to agree with it.
When all findings are checked, reply with one line per finding: id and verdict.

Code under review (line numbers are not part of the files):
{{{memory.CODE_CONTEXT}}}
""",
    tools=[run_test, mark_not_testable, static_analysis],
    include_contents="none",
    generate_content_config=generation_config(),
)
