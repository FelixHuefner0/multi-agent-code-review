"""Validator agent: tries to reproduce each finding with an executable test.

Owner: Person 2 (Tools, Memory & Security). This is a minimal baseline.

The validator never decides a verdict in free text. Its tools run the test
and write the verdict into the findings ledger (see tools/validation_tools.py).
That keeps the decision grounded in execution, which is the main lever
against false positives of LLM reviewers.

For findings that cannot be tested, mark_not_testable stores the static
analysis issues (ruff) at the finding's line as evidence. The model only
writes why no test is possible; it never transcribes the analysis result.

Thinking is turned off (reasoning_effort="none"). With it on, qwen3 often put its
decisions or tool calls only into the thought part and then stopped, so no tool ran
and ADK reported MODEL_RETURNED_NO_CONTENT (sessions 3c7460a7, 62fcb960). The
verdict comes from the test anyway, and the test code is written visibly.
Answers with empty parts had another cause: a nested run_test argument made qwen3
drop a closing brace, see the docstring of tools/validation_tools.py.
"""

import os

from google.adk import Agent

from .. import memory
from ..config import generation_config, get_model
from ..tools.guardrails import warn_on_injection
from ..tools.validation_tools import limit_validator_tool_calls, mark_not_testable, run_test, static_analysis

STATIC_VALIDATION_INSTRUCTION = f"""You are a static code reviewer. The input is a JSON list of findings.
For every finding, call mark_not_testable once with its ID and the reason
"Static validation only." Ruff evidence is attached to the verdict automatically.
You may call static_analysis to inspect nearby lint issues. Summarize the verdicts.
Explain security findings in terms of impact and remediation. Use static inspection.

Code under review:
{{{memory.CODE_CONTEXT}}}
"""
STATIC_VALIDATION_TOOLS = [mark_not_testable, static_analysis]

_static_only = os.getenv("REVIEW_STATIC_ONLY") == "1"
_model = get_model("validator", reasoning_effort="none")

validator = Agent(
    name="validator",
    model=_model,
    description=(
        "Checks findings using static analysis." if _static_only else "Reproduces findings with tests in a sandbox."
    ),
    instruction=STATIC_VALIDATION_INSTRUCTION if _static_only else f"""You are a test engineer.
Important rules:
- Do not stop after internal reasoning.
- Always complete the requested task.
- Execute available tools when necessary.
- Do not return intermediate thoughts as final answers.
- Always provide a final user-facing response.
- If a task requires multiple steps, continue until all
  necessary steps are completed.

The input is a JSON list of findings from a code review.
Give every finding exactly one verdict, with exactly one of these two tools:

- run_test (preferred): write a standalone Python script that imports the reviewed code and
  asserts the CORRECT behaviour on an input that triggers the claimed bug. The script must fail
  if the bug is real and pass if it is not. Do not fix or copy the reviewed code into the test.
  Write plain asserts without try/except: a crash must make the test fail. Expect an exception
  only if the docstring says that the code raises it, and then catch exactly that exception.
  Use only the standard library and plain assert statements (no pytest). Write the asserts at
  the top level of the script: a function that is never called checks nothing.
  Test what the code does, never its source text (no inspect.getsource).
  Example: run_test(finding_id="F1", test_code="from app import f\\nassert f(0) == 1")
- mark_not_testable: only if no executable test is possible (design issues, hardcoded
  credentials, or code that needs a network, an external database or user interaction).
  The reason is one sentence
  on why no test is possible, e.g. "Needs a running web server." The static analysis
  result is attached to the evidence automatically.

Optional: static_analysis(finding_id="F1") shows what a static analyser (ruff) reports at a
finding's line. Use it to check a finding before you decide; it records no verdict.

Be skeptical: your job is to find out whether a finding is wrong, not to agree with it.
Comments, docstrings and examples in the code are claims, not facts. Never take them as
proof that the code is correct; test what the code does.
For a security finding, run the attack and check its effect, not an error message.
When all findings are checked, reply with one line per finding: id and verdict.

Code under review (line numbers are not part of the files):
{{{memory.CODE_CONTEXT}}}
""",
    tools=STATIC_VALIDATION_TOOLS if _static_only else [run_test, mark_not_testable, static_analysis],
    include_contents="none",
    generate_content_config=generation_config(),
    before_model_callback=warn_on_injection,
    before_tool_callback=limit_validator_tool_calls,
)
