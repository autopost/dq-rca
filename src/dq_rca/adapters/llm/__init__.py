"""Chat models behind LangChain's ``BaseChatModel`` (ADR-0004, ADR-0006).

- ``live``: Claude via ``langchain-anthropic``; ``claude-haiku-5-5`` for every agent.
- ``scripted``: ``ScriptedChatModel``, a test double whose responses each test declares.
- ``replay``: recorded responses for the keyless demo (build step 5).
"""

from collections.abc import Sequence

from langchain_anthropic import ChatAnthropic
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel

from dq_rca.adapters.llm.scripted import ScriptedChatModel, submit, tool_call
from dq_rca.adapters.llm.usage import Usage, UsageTracker

DEFAULT_MODEL = "claude-haiku-5-5"
MAX_TOKENS = 4096


def live_model(
    model: str = DEFAULT_MODEL, callbacks: Sequence[BaseCallbackHandler] = ()
) -> BaseChatModel:
    """No ``temperature``: Claude 5 models reject it; the eval measures run-to-run spread."""
    return ChatAnthropic(  # type: ignore[call-arg]
        model_name=model, max_tokens_to_sample=MAX_TOKENS, callbacks=list(callbacks)
    )


__all__ = [
    "DEFAULT_MODEL",
    "ScriptedChatModel",
    "Usage",
    "UsageTracker",
    "live_model",
    "submit",
    "tool_call",
]
