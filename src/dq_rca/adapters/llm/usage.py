"""Token usage and cost of live model calls, collected through a LangChain callback.

The eval records these per run and stops at a budget (step 5); the CLI prints them.
"""

from dataclasses import dataclass
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult

PRICES_PER_MILLION: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
}
"""USD per million input and output tokens, list price as of 2026-12."""


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def cost(self, model: str) -> float:
        input_price, output_price = PRICES_PER_MILLION[model]
        return (self.input_tokens * input_price + self.output_tokens * output_price) / 1e6


class UsageTracker(BaseCallbackHandler):
    def __init__(self) -> None:
        self.usage = Usage()

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        for generations in response.generations:
            for generation in generations:
                metadata = getattr(getattr(generation, "message", None), "usage_metadata", None)
                if metadata:
                    self.usage.calls += 1
                    self.usage.input_tokens += metadata.get("input_tokens", 0)
                    self.usage.output_tokens += metadata.get("output_tokens", 0)
