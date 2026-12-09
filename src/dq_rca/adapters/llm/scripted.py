"""``ScriptedChatModel``: a chat-model test double (ADR-0004).

Each test declares the responses, including deliberately wrong ones (hallucinated
evidence ids, invalid arguments, no tool call), so the graph's guardrails are tested
against failures a real model produces only rarely. The model records what it was
asked and which tools were bound, so tests can assert on budgets and prompts.
"""

import itertools
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from pydantic import Field, PrivateAttr

_ids = itertools.count(1)


def tool_call(name: str, **arguments: Any) -> AIMessage:
    """A scripted response that calls one tool."""
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": arguments, "id": f"call_{next(_ids)}"}],
    )


def submit(**arguments: Any) -> AIMessage:
    return tool_call("submit_diagnosis", **arguments)


Response = AIMessage | Callable[[list[BaseMessage]], AIMessage]
"""A fixed message, or a function of the conversation (to cite ids only known at run time)."""


class ScriptedChatModel(BaseChatModel):
    responses: list[Any]
    """``Response`` items."""
    received: list[list[BaseMessage]] = Field(default_factory=list)
    """Messages of each call, in order."""
    bound_tools: list[list[str]] = Field(default_factory=list)
    """Names of the tools bound for each call, in order."""
    _next: int = PrivateAttr(default=0)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: Any = None, **kwargs: Any
    ) -> Runnable[LanguageModelInput, AIMessage]:
        names = [t["name"] if isinstance(t, dict) else getattr(t, "name", str(t)) for t in tools]
        return self.bind(tool_names=names, tool_choice=tool_choice, **kwargs)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self._next >= len(self.responses):
            raise AssertionError(f"script exhausted after {len(self.responses)} responses")
        self.received.append(list(messages))
        self.bound_tools.append(list(kwargs.get("tool_names", [])))
        scripted = self.responses[self._next]
        if callable(scripted):
            scripted = scripted(list(messages))
        # A copy: the graph stamps ids on messages, and a script may repeat a response.
        response = scripted.model_copy(deep=True)
        self._next += 1
        return ChatResult(generations=[ChatGeneration(message=response)])

    @property
    def calls(self) -> int:
        return self._next
