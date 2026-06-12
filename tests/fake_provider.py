"""Scripted Provider for tests: replays queued Completions, records every call."""
from __future__ import annotations

from bombench.providers import Completion, Provider


class FakeProvider(Provider):
    def __init__(self, completions: list[Completion]):
        self._queue = list(completions)
        self.calls: list[dict] = []

    def complete(self, *, system, messages, tools=None) -> Completion:
        self.calls.append({"system": system, "messages": list(messages), "tools": tools})
        return self._queue.pop(0)
