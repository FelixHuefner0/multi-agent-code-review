"""Model configuration: every agent gets its LLM from environment variables.

All models go through LiteLLM, so one code path covers a LiteLLM proxy,
FH Lion, OpenAI, Gemini, Anthropic and local Ollama models. See .env.example.

Each setting is looked up per role first, then globally:

    REVIEWER_MODEL  →  MODEL
    REVIEWER_API_BASE  →  LLM_API_BASE
    REVIEWER_API_KEY  →  LLM_API_KEY

so different agents can run on different models (model heterogeneity).
"""

import os
from typing import Literal

from dotenv import load_dotenv
from google.adk.models.lite_llm import LiteLlm
from google.genai import types

load_dotenv()

Role = Literal["supervisor", "reviewer", "validator"]

DEFAULT_MODEL = "ollama_chat/qwen3:14b"


def _setting(role: Role, name: str, global_name: str) -> str | None:
    value = os.getenv(f"{role.upper()}_{name}") or os.getenv(global_name)
    return value or None


def get_model(role: Role, reasoning_effort: str | None = None) -> LiteLlm:
    """Returns the LLM configured for one agent role.

    reasoning_effort is passed on to LiteLLM unchanged; None keeps the model's default.
    With Ollama, "none" turns thinking off (LiteLLM sends think=false). Other providers
    may treat the value differently, so check it when switching models.
    """
    options = {
        "api_base": _setting(role, "API_BASE", "LLM_API_BASE"),
        "api_key": _setting(role, "API_KEY", "LLM_API_KEY"),
        "reasoning_effort": reasoning_effort,
    }
    return LiteLlm(
        model=_setting(role, "MODEL", "MODEL") or DEFAULT_MODEL,
        **{key: value for key, value in options.items() if value},
    )


def generation_config() -> types.GenerateContentConfig:
    """Sampling settings shared by all agents. Temperature 0 keeps benchmark runs comparable."""
    return types.GenerateContentConfig(temperature=float(os.getenv("LLM_TEMPERATURE", "0")))


# Upper bound for the code we put into a prompt (short-term memory budget).
# Roughly 4 characters per token: 24 000 chars ≈ 6k tokens, which leaves room for instructions
# and answers in the 12k-token default context of Ollama. Raise it for larger context windows.
MAX_CONTEXT_CHARS = int(os.getenv("MAX_CONTEXT_CHARS", "24000"))

# How many times the reviewer may contest refuted findings (literature: keep debates short).
MAX_DEBATE_ROUNDS = 1
