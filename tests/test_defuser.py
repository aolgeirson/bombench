import json

import pytest

from bombench.agents import DefuserAgent, TurnOutcome
from bombench.events import EventLog
from bombench.game_client import GameClient
from bombench.prompts import DEFUSER_SYSTEM
from bombench.providers import Completion, ToolCall
from tests.fake_bridge import FakeBridgeServer
from tests.fake_provider import FakeProvider


@pytest.fixture
def game():
    server = FakeBridgeServer()
    client = GameClient("127.0.0.1", server.port)
    yield client
    client.close()
    server.close()


def make_defuser(tmp_path, game, completions, max_actions=10):
    log = EventLog(tmp_path / "events.jsonl")
    agent = DefuserAgent("defuser", FakeProvider(completions), DEFUSER_SYSTEM, log,
                         game, max_actions_per_round=max_actions)
    return agent, log


def test_observe_then_message_ends_turn(tmp_path, game):
    agent, log = make_defuser(tmp_path, game, [
        Completion(tool_calls=[ToolCall("c1", "observe", {})]),
        Completion(tool_calls=[ToolCall("c2", "send_message",
                                        {"text": "4 wires: red blue yellow blue"})]),
    ])
    outcome = agent.take_turn(None, round=1)
    assert outcome == TurnOutcome("message", "4 wires: red blue yellow blue")
    # observe result was fed back as a tool_result containing the serial
    results = [p for m in agent.history for p in m["content"] if p["type"] == "tool_result"]
    assert "AB3CD1" in results[0]["content"]
    log.close()
    types = [e.type for e in EventLog.read(tmp_path / "events.jsonl")]
    assert "observation" in types


def test_winning_act_returns_game_over(tmp_path, game):
    agent, log = make_defuser(tmp_path, game, [
        Completion(tool_calls=[ToolCall("c1", "act", {"module_id": 1, "command": "cut 3"})]),
    ])
    outcome = agent.take_turn("Cut the third wire.", round=2)
    assert outcome == TurnOutcome("game_over", "defused")
    log.close()
    events = EventLog.read(tmp_path / "events.jsonl")
    result = next(e for e in events if e.type == "action_result")
    assert result.data["result"] == "success" and result.data["bomb"] == "defused"


def test_strike_is_reported_not_fatal(tmp_path, game):
    agent, log = make_defuser(tmp_path, game, [
        Completion(tool_calls=[ToolCall("c1", "act", {"module_id": 1, "command": "cut 1"})]),
        Completion(tool_calls=[ToolCall("c2", "send_message", {"text": "that struck!"})]),
    ])
    outcome = agent.take_turn("Cut the first wire.", round=1)
    assert outcome.kind == "message"
    log.close()
    result = next(e for e in EventLog.read(tmp_path / "events.jsonl")
                  if e.type == "action_result")
    assert result.data["result"] == "strike" and result.data["strikes"] == 1


def test_action_cap_ends_turn(tmp_path, game):
    agent, log = make_defuser(tmp_path, game, [
        Completion(tool_calls=[ToolCall("c1", "act", {"module_id": 1, "command": "cut 1"})]),
    ], max_actions=1)
    outcome = agent.take_turn(None, round=1)
    assert outcome == TurnOutcome("capped", None)
    log.close()


def test_end_session(tmp_path, game):
    agent, log = make_defuser(tmp_path, game, [
        Completion(tool_calls=[ToolCall("c1", "end_session", {"reason": "done"})]),
    ])
    assert agent.take_turn(None, round=1) == TurnOutcome("end_session", "done")
    log.close()


def test_plain_text_gets_nudged_to_tools(tmp_path, game):
    agent, log = make_defuser(tmp_path, game, [
        Completion(text="I think I should cut wire 3."),
        Completion(tool_calls=[ToolCall("c1", "send_message", {"text": "hello expert"})]),
    ])
    outcome = agent.take_turn(None, round=1)
    assert outcome.kind == "message"
    nudges = [p for m in agent.history if m["role"] == "user"
              for p in m["content"]
              if p["type"] == "text" and "send_message" in p["text"]]
    assert nudges
    log.close()


def test_no_consecutive_user_messages_after_capped_turn(tmp_path, game):
    agent, log = make_defuser(tmp_path, game, [
        Completion(tool_calls=[ToolCall("c1", "act", {"module_id": 1, "command": "cut 1"})]),
        Completion(tool_calls=[ToolCall("c2", "send_message", {"text": "ok"})]),
    ], max_actions=1)
    assert agent.take_turn(None, round=1).kind == "capped"
    agent.take_turn(None, round=2)
    roles = [m["role"] for m in agent.history]
    assert all(a != b for a, b in zip(roles, roles[1:]))
    log.close()


def test_observe_only_loop_is_capped(tmp_path, game):
    """A model that only calls observe (never acts/messages) must still hit the
    cap and end the turn — not loop forever making LLM calls. Guards the
    latent hang exposed by the real-LLM smoke test."""
    observe = Completion(tool_calls=[ToolCall("c1", "observe", {})])

    class _CountingProvider(FakeProvider):
        def __init__(self, limit):
            super().__init__([])
            self.limit = limit
            self.count = 0

        def complete(self, **kwargs):
            self.count += 1
            if self.count > self.limit:
                raise AssertionError(
                    f"observe-loop not capped: made {self.count} LLM calls")
            return observe

    provider = _CountingProvider(limit=20)
    log = EventLog(tmp_path / "events.jsonl")
    agent = DefuserAgent("defuser", provider, DEFUSER_SYSTEM, log,
                         game, max_actions_per_round=4)
    outcome = agent.take_turn(None, round=1)
    assert outcome == TurnOutcome("capped", None)
    assert game.observe()["state"] == "active"
    log.close()


def test_calls_after_terminal_tool_are_skipped(tmp_path, game):
    agent, log = make_defuser(tmp_path, game, [
        Completion(tool_calls=[
            ToolCall("c1", "send_message", {"text": "checking in"}),
            ToolCall("c2", "act", {"module_id": 1, "command": "cut 3"}),
        ]),
    ])
    outcome = agent.take_turn(None, round=1)
    assert outcome == TurnOutcome("message", "checking in")
    assert game.observe()["state"] == "active"  # act was not executed
    results = [p for m in agent.history for p in m["content"] if p["type"] == "tool_result"]
    assert results[1]["content"] == "skipped: turn already ended"
    log.close()
