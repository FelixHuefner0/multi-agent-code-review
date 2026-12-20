"""Reviewer agent: finds candidate issues and defends them once if challenged.

Owner: Person 3 (Evaluation & Benchmarking). This is a minimal baseline.

The reviewer appears twice in the workflow:
  reviewer  – reports candidate findings (constrained to FindingList)
  rebuttal  – sees the findings the validator could not reproduce and either
              withdraws them or restates them more precisely (one round only)
"""

from google.adk import Agent

from .. import memory
from ..config import generation_config, get_model
from ..schemas import FindingList
from ..tools.guardrails import warn_on_injection

_LENSES = """Review lenses:
- correctness: logic errors, off-by-one, wrong conditions, unhandled edge cases (empty input,
  None, zero, negative numbers), wrong return values, broken error handling.
- security (OWASP Top 10): injection (SQL, shell, path traversal), unsafe deserialization,
  hard-coded secrets, missing input validation, broken access control, weak cryptography.
- design: violated responsibilities, leaky abstractions, duplicated logic, changes that break
  callers or the existing architecture."""

reviewer = Agent(
    name="reviewer",
    model=get_model("reviewer"),
    description="Finds candidate issues in the code under review.",
    instruction=f"""You are a senior code reviewer. The input is the review plan from your lead.
Report real problems in the code below, not style preferences.

{_LENSES}

Rules:
- Only report issues you can explain with a concrete input or scenario.
- For each correctness finding, trace one concrete input through the branches
  and operations that actually execute. In the explanation, state the input,
  the actual result or exception, and the result required by the task.
- Point to the line that causes the mismatch. If the example behaves as
  specified, leave the finding out.
- Use the line numbers shown in the code. Give ids F1, F2, ...
- Fewer precise findings are better than many vague ones. An empty list is a valid answer.

Code under review:
{{{memory.CODE_CONTEXT}}}
""",
    output_schema=FindingList,
    include_contents="none",
    generate_content_config=generation_config(),
    before_model_callback=warn_on_injection,
)

rebuttal = Agent(
    name="reviewer_rebuttal",
    model=get_model("reviewer"),
    description="Withdraws or restates findings the validator could not reproduce.",
    instruction=f"""You are a senior code reviewer. The validator tried to reproduce the findings
in the input with executable tests and failed (verdict refuted or inconclusive, see evidence).

For each finding:
- If the evidence shows you were wrong, withdraw it: leave it out of your answer.
- If you are still sure it is a real bug, return it with the SAME id and a more precise
  explanation that names a concrete input that triggers it.

Code under review:
{{{memory.CODE_CONTEXT}}}
""",
    output_schema=FindingList,
    include_contents="none",
    generate_content_config=generation_config(),
    before_model_callback=warn_on_injection,
)
