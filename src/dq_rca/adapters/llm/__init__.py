"""Chat models behind LangChain's ``BaseChatModel`` (ADR-0004, ADR-0006).

- ``live``: Claude via ``langchain-anthropic``; ``claude-haiku-5-5`` for every agent.
- ``scripted``: ``ScriptedChatModel``, a test double whose responses each test declares.
- ``replay``: recorded responses for the keyless demo (build step 5).
"""

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel

from dq_rca.adapters.llm.scripted import ScriptedChatModel, submit, tool_call

DEFAULT_MODEL = "claude-haiku-5-5"
MAX_TOKENS = 4096


def live_model(model: str = DEFAULT_MODEL) -> BaseChatModel:
    """Deterministic-leaning settings: temperature 0 for reproducible evaluation."""
    return ChatAnthropic(model_name=model, temperature=0, max_tokens_to_sample=MAX_TOKENS)  # type: ignore[call-arg]


__all__ = ["DEFAULT_MODEL", "ScriptedChatModel", "live_model", "submit", "tool_call"]
