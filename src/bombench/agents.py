"""Agents: shared machinery in BaseAgent; Defuser and Expert specialize it."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from bombench.events import EventLog
from bombench.game_client import GameClient
from bombench.providers import Completion, Provider


class BaseAgent:
    """Owns the private scratchpad (history), provider, and llm_call accounting."""

    def __init__(
        self, name: str, provider: Provider, system_prompt: str, log: EventLog
    ):
        self.name = name
        self.provider = provider
        self.system_prompt = system_prompt
        self.log = log
        self.history: list[dict] = []

    def _complete(self, round: int, tools: list[dict] | None = None) -> Completion:
        completion = self.provider.complete(
            system=self.system_prompt, messages=self.history, tools=tools
        )
        parts: list[dict] = []
        if completion.text:
            parts.append({"type": "text", "text": completion.text})
        for call in completion.tool_calls:
            parts.append(
                {
                    "type": "tool_call",
                    "id": call.id,
                    "name": call.name,
                    "args": call.args,
                }
            )
        if not parts:
            parts.append({"type": "text", "text": "(no response)"})
        self.history.append({"role": "assistant", "content": parts})
        # AI: record the chain-of-thought and final response text alongside usage
        # so the event log preserves the full reasoning trace, not just token counts.
        self.log.emit(
            "llm_call",
            round=round,
            agent=self.name,
            reasoning=completion.reasoning,
            response=completion.text,
            usage=completion.usage,
        )
        return completion


class ExpertAgent(BaseAgent):
    """Bridge to the manual: one prompt-response step per round, PDF attached once."""

    def __init__(
        self,
        name: str,
        provider: Provider,
        system_prompt: str,
        log: EventLog,
        manual_pdf: Path | None = None,
    ):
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


DEFUSER_TOOLS = [
    {
        "name": "observe",
        "description": "Look at the bomb. Without module_id: the full bomb (timer, strikes, "
        "edgework, module list). With module_id: that module's visible state.",
        "input_schema": {
            "type": "object",
            "properties": {
                "module_id": {
                    "type": "integer",
                    "description": "Module to inspect; omit for the whole bomb.",
                }
            },
        },
    },
    {
        "name": "act",
        "description": "Execute a command on a module. Command syntax is module-specific: "
        "wires -> 'cut <n>' (1-based); button -> 'tap', 'hold', or 'release <digit>' "
        "(holding reveals a colored strip; then release when the countdown shows "
        "that digit); keypad -> 'press <positions>', e.g. 'press 2 4 1 3'. Wrong "
        "actions cause strikes; three strikes detonate the bomb.",
        "input_schema": {
            "type": "object",
            "properties": {
                "module_id": {"type": "integer"},
                "command": {"type": "string"},
            },
            "required": ["module_id", "command"],
        },
    },
    {
        "name": "send_message",
        "description": "Send a message to the Expert and wait for their reply. Ends your turn.",
        "input_schema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "end_session",
        "description": "Give up and quit this attempt; call ONLY when you cannot solve the "
        "bomb. Defusal and detonation end the exercise automatically, so this is "
        "solely for abandoning. A rejected command means wrong syntax, NOT a broken "
        "module — don't quit over it. Your call alone.",
        "input_schema": {
            "type": "object",
            "properties": {"reason": {"type": "string"}},
            "required": ["reason"],
        },
    },
]


@dataclass
class TurnOutcome:
    kind: str  # "message" | "end_session" | "capped" | "game_over"
    text: str | None = None


# AI: observe/empty-reply loops don't spend the act budget (observing is free by
# design — timer paused, turn-based), but they must still terminate. This bounds
# total LLM calls per turn as a generous multiple of the act budget so a model
# that only ever observes can't loop forever making API calls.
_ITERATIONS_PER_ACTION = 4


class DefuserAgent(BaseAgent):
    """Plays the bomb through tool calls; owns the inner observe/act loop."""

    def __init__(
        self,
        name: str,
        provider: Provider,
        system_prompt: str,
        log: EventLog,
        game: GameClient,
        max_actions_per_round: int,
    ):
        super().__init__(name, provider, system_prompt, log)
        self.game = game
        self.max_actions = max_actions_per_round

    def _append_user_text(self, text: str) -> None:
        # A capped turn can leave history ending on a user message (tool
        # results); both provider APIs require alternating roles, so merge
        # instead of appending a second consecutive user message. Internal
        # user messages keep tool_result parts before text parts.
        part = {"type": "text", "text": text}
        if self.history and self.history[-1]["role"] == "user":
            self.history[-1]["content"].append(part)
        else:
            self.history.append({"role": "user", "content": [part]})

    def take_turn(self, expert_message: str | None, round: int) -> TurnOutcome:
        text = (
            f"Message from Expert:\n{expert_message}"
            if expert_message
            else "No message from the Expert. Observe the bomb and proceed."
        )
        self._append_user_text(text)
        actions = 0
        iterations = 0
        max_iterations = self.max_actions * _ITERATIONS_PER_ACTION
        while True:
            iterations += 1
            if iterations > max_iterations:
                return TurnOutcome("capped")
            completion = self._complete(round, tools=DEFUSER_TOOLS)
            if not completion.tool_calls:
                # Plain text goes nowhere; nudge once and count it against the cap
                # so a tool-less model can't loop forever.
                actions += 1
                if actions >= self.max_actions:
                    return TurnOutcome("capped")
                self._append_user_text(
                    "Use a tool. To talk to the Expert, call send_message."
                )
                continue
            results: list[dict] = []
            outcome: TurnOutcome | None = None
            for call in completion.tool_calls:
                if outcome:
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_call_id": call.id,
                            "content": "skipped: turn already ended",
                        }
                    )
                    continue
                if call.name == "send_message":
                    outcome = TurnOutcome("message", call.args["text"])
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_call_id": call.id,
                            "content": "sent",
                        }
                    )
                elif call.name == "end_session":
                    outcome = TurnOutcome("end_session", call.args.get("reason", ""))
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_call_id": call.id,
                            "content": "session ended",
                        }
                    )
                elif call.name == "observe":
                    data = self.game.observe(call.args.get("module_id"))
                    self.log.emit(
                        "observation",
                        round=round,
                        module_id=call.args.get("module_id"),
                        data=data,
                    )
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_call_id": call.id,
                            "content": json.dumps(data),
                        }
                    )
                elif call.name == "act":
                    actions += 1
                    self.log.emit(
                        "action",
                        round=round,
                        module_id=call.args["module_id"],
                        command=call.args["command"],
                    )
                    self.game.set_timer(True)
                    data = self.game.act(call.args["module_id"], call.args["command"])
                    self.game.set_timer(False)
                    self.log.emit("action_result", round=round, **data)
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_call_id": call.id,
                            "content": json.dumps(data),
                        }
                    )
                    if data.get("bomb") in ("defused", "exploded"):
                        outcome = TurnOutcome("game_over", data["bomb"])
                else:
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_call_id": call.id,
                            "content": f"unknown tool: {call.name}",
                        }
                    )
            self.history.append({"role": "user", "content": results})
            if outcome:
                return outcome
            if actions >= self.max_actions:
                return TurnOutcome("capped")
