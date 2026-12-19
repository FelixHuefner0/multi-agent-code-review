"""Supervisor agent: plans the review and makes the final call.

Owner: Person 1 (Architecture & Orchestration).

The supervisor appears twice in the workflow:
  planner   – reads the change and tells the reviewer where to look
  decider   – reads the validated findings ledger and writes the verdict

Like the "review board" in VulTrial and the QA-checker in CodeAgent, it does
not hunt for bugs itself. It also cannot overrule a test: confirmed findings
are always reported and refuted ones never are (see agent.assemble_review).
It only decides about findings that could not be tested.
"""

import os

from google.adk import Agent

from .. import memory
from ..config import generation_config, get_model
from ..schemas import SupervisorDecision
from ..tools.guardrails import warn_on_injection
from ..tools.long_term_memory import recall_for_decider, remember_after_decider

planner = Agent(
    name="supervisor_planner",
    model=get_model("supervisor", reasoning_effort=os.getenv("PLANNER_REASONING_EFFORT") or None),
    description="Plans the code review.",
    instruction=f"""You lead a code review team. Read the change below and write a short review plan
for the reviewer. Do not list findings yourself.

1. What the change does, in one or two sentences.
2. The three to five places (file and line) most likely to contain a bug, and why.
3. Which review lenses matter here: correctness, security, design.

Code under review:
{{{memory.CODE_CONTEXT}}}
""",
    include_contents="none",
    generate_content_config=generation_config(),
    before_model_callback=warn_on_injection,
)

decider = Agent(
    name="supervisor_decider",
    model=get_model("supervisor"),
    description="Writes the final review decision from the validated findings.",
    instruction=f"""You lead a code review team. The input lists every finding together with the
verdict of the validator, who tried to reproduce it with an executable test:
  confirmed     – a test reproduced the bug
  refuted       – a test showed the claimed behaviour does not happen
  not_testable  – cannot be checked with a test (design issues, some security issues)
  inconclusive  – the test itself did not work

Decide:
- keep_unverified: the ids of not_testable or inconclusive findings that are still clearly
  real and worth the author's time. Leave out anything speculative.
- recommendation: request_changes if any confirmed or kept finding has severity high or
  critical, otherwise approve.
- summary: three to five sentences for the author of the change.

Code under review:
{{{memory.CODE_CONTEXT}}}
""",
    output_schema=SupervisorDecision,
    include_contents="none",
    generate_content_config=generation_config(),
    before_model_callback=[warn_on_injection, recall_for_decider],
    after_agent_callback=remember_after_decider,
)
