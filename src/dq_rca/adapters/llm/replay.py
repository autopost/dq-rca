"""Recorded model responses for the keyless demo (ADR-0004).

The eval records, per incident, the model's responses in the order the graph asked for
them. Replay feeds them back through ``ScriptedChatModel``: keyed by scenario, seed,
configuration and incident, not by request hash, so a prompt change does not break a
recording. The graph's checks still run on replay; a recording that no longer fits the
evidence (stale after a code change) fails them, and the demo says so.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, message_to_dict, messages_from_dict
from langchain_core.outputs import LLMResult


class ResponseRecorder(BaseCallbackHandler):
    """Collects every response; ``take()`` returns and clears them (one incident)."""

    def __init__(self) -> None:
        self._responses: list[AIMessage] = []

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        for generations in response.generations:
            for generation in generations:
                message = getattr(generation, "message", None)
                if isinstance(message, AIMessage):
                    self._responses.append(message)

    def take(self) -> list[AIMessage]:
        taken, self._responses = self._responses, []
        return taken


@dataclass
class Recording:
    model: str
    recorded_at: str
    commit: str
    incidents: dict[str, list[AIMessage]] = field(default_factory=dict)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        document = {
            "model": self.model,
            "recorded_at": self.recorded_at,
            "commit": self.commit,
            "incidents": {
                incident: [message_to_dict(m) for m in messages]
                for incident, messages in self.incidents.items()
            },
        }
        path.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n")

    @classmethod
    def load(cls, path: Path) -> "Recording":
        document = json.loads(path.read_text())
        incidents: dict[str, list[AIMessage]] = {}
        for incident, messages in document["incidents"].items():
            restored = messages_from_dict(messages)
            incidents[incident] = [m for m in restored if isinstance(m, AIMessage)]
        return cls(
            model=document["model"],
            recorded_at=document["recorded_at"],
            commit=document["commit"],
            incidents=incidents,
        )

    def label(self) -> str:
        return f"replay (recorded from {self.model} on {self.recorded_at}, commit {self.commit})"
