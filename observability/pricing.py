"""Token-based estimates in USD. Never infer a remote provider's rate."""

import json
import logging
import math
import os
from functools import lru_cache

LOGGER = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _rates(raw: str) -> dict[str, tuple[float, float]]:
    try:
        rates = {}
        for model, prices in json.loads(raw).items():
            values = (prices["input"], prices["output"])
            if not all(type(v) in (float, int) and math.isfinite(v) and 0 <= v <= 1e9 for v in values):
                raise ValueError
            rates[model] = values
        return rates
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        LOGGER.warning("Invalid REVIEW_PRICES_USD_PER_MILLION. Remote estimates disabled.")
        return {}


def estimate_usd(model: str, counts: dict[str, int]) -> float | None:
    rates = _rates(os.getenv("REVIEW_PRICES_USD_PER_MILLION") or "{}")
    if model not in rates:
        return 0.0 if model.startswith(("ollama/", "ollama_chat/")) else None
    if "input" not in counts or "output" not in counts:
        return None
    prompt, completion = rates[model]
    return (counts["input"] * prompt + counts["output"] * completion) / 1_000_000
