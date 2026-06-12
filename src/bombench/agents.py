"""Agents: shared machinery in BaseAgent; Defuser and Expert specialize it."""
from __future__ import annotations

from pathlib import Path

from bombench.events import EventLog
from bombench.providers import Completion, Provider


class BaseAgent:
    """Owns the private scratchpad (history), provider, and llm_call accounting."""

    def __init__(self, name: str, provider: Provider, system_prompt: str, log: EventLog):
        self.name = name
        self.provider = provider
        self.system_prompt = system_prompt
        self.log = log
        self.history: list[dict] = []

    def _complete(self, round: int, tools: list[dict] | None = None) -> Completion:
        completion = self.provider.complete(
            system=self.system_prompt, messages=self.history, tools=tools)
        parts: list[dict] = []
        if completion.text:
            parts.append({"type": "text", "text": completion.text})
        for call in completion.tool_calls:
            parts.append({"type": "tool_call", "id": call.id,
                          "name": call.name, "args": call.args})
        self.history.append({"role": "assistant", "content": parts})
        self.log.emit("llm_call", round=round, agent=self.name, usage=completion.usage)
        return completion


class ExpertAgent(BaseAgent):
    """Bridge to the manual: one prompt-response step per round, PDF attached once."""

    def __init__(self, name: str, provider: Provider, system_prompt: str,
                 log: EventLog, manual_pdf: Path | None = None):
        super().__init__(name, provider, system_prompt, log)
        self.manual_pdf = manual_pdf
        self._manual_attached = False

    def respond(self, message: str, round: int) -> str:
        parts: list[dict] = []
        if self.manual_pdf and not self._manual_attached:
            parts.append({"type": "pdf", "path": str(self.manual_pdf)})
            self._manual_attached = True
        parts.append({"type": "text", "text": message})
        self.history.append({"role": "user", "content": parts})
        return self._complete(round).text or ""
