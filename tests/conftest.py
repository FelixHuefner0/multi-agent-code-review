"""Shared fixtures. Tests in this folder never call a real LLM."""

import json
from collections.abc import AsyncGenerator

import pytest
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import Field


def text(value: str | dict) -> types.Part:
    return types.Part(text=value if isinstance(value, str) else json.dumps(value))


def tool_call(name: str, **args) -> types.Part:
    return types.Part(function_call=types.FunctionCall(name=name, args=args))


class ScriptedLlm(BaseLlm):
    """Replays a fixed list of model turns and remembers every request it got."""

    model: str = "scripted"
    turns: list[types.Part]
    requests: list[LlmRequest] = Field(default_factory=list)

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False) -> AsyncGenerator[LlmResponse, None]:
        self.requests.append(llm_request)
        part = self.turns.pop(0)
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


@pytest.fixture(autouse=True)
def no_long_term_memory(monkeypatch):
    """Tests never call an embedding model or touch the real memory database."""
    monkeypatch.setenv("LONG_TERM_MEMORY", "off")


@pytest.fixture(autouse=True)
def no_real_llm(monkeypatch):
    """Every agent fails fast unless a test scripts it, so no test reaches a real model."""
    from code_review.agent import root_agent

    for node in root_agent.graph.nodes:
        if hasattr(node, "model"):
            monkeypatch.setattr(node, "model", ScriptedLlm(turns=[], requests=[]))


@pytest.fixture
def script(monkeypatch):
    """Replaces the model of an agent in the workflow: script(agent, [turn, turn, ...]).

    The Workflow copies agents into its graph, so the copy in the graph is patched.
    """
    from code_review.agent import root_agent

    def assign(agent, turns: list[types.Part]) -> ScriptedLlm:
        llm = ScriptedLlm(turns=list(turns), requests=[])
        node = next(node for node in root_agent.graph.nodes if node.name == agent.name)
        monkeypatch.setattr(node, "model", llm)
        return llm

    return assign
