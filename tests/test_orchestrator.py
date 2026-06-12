import pytest

from bombench.agents import DefuserAgent, ExpertAgent
from bombench.config import AgentConfig, RunConfig
from bombench.events import EventLog
from bombench.game_client import GameClient
from bombench.orchestrator import Orchestrator
from bombench.prompts import DEFUSER_SYSTEM, EXPERT_SYSTEM
from bombench.providers import Completion, ToolCall
from tests.fake_bridge import FakeBridgeServer
from tests.fake_provider import FakeProvider


def make_config(max_rounds=10):
    return RunConfig(mission="wires_v1", max_rounds=max_rounds, max_actions_per_round=10,
                     bridge_host="127.0.0.1", bridge_port=0,
                     defuser=AgentConfig("openrouter", "test"),
                     expert=AgentConfig("anthropic", "test"))


def run_session(tmp_path, defuser_completions, expert_completions, max_rounds=10):
    server = FakeBridgeServer()
    game = GameClient("127.0.0.1", server.port)
    log = EventLog(tmp_path / "events.jsonl")
    config = make_config(max_rounds)
    defuser = DefuserAgent("defuser", FakeProvider(defuser_completions), DEFUSER_SYSTEM,
                           log, game, config.max_actions_per_round)
    expert = ExpertAgent("expert", FakeProvider(expert_completions), EXPERT_SYSTEM, log)
    reason = Orchestrator(game, defuser, expert, log, config).run()
    log.close()
    game.close()
    server.close()
    return reason, EventLog.read(tmp_path / "events.jsonl")


def test_full_session_defused(tmp_path):
    reason, events = run_session(
        tmp_path,
        defuser_completions=[
            Completion(tool_calls=[ToolCall("c1", "observe", {})]),
            Completion(tool_calls=[ToolCall("c2", "send_message",
                                            {"text": "4 wires: red blue yellow blue"})]),
            Completion(tool_calls=[ToolCall("c3", "act",
                                            {"module_id": 1, "command": "cut 3"})]),
        ],
        expert_completions=[Completion(text="Cut the third wire.")],
    )
    assert reason == "defused"
    types = [e.type for e in events]
    assert types[0] == "run_start" and types[-1] == "session_end"
    assert events[0].data["modules"] == 1
    messages = [e for e in events if e.type == "message"]
    assert [m.data["sender"] for m in messages] == ["defuser", "expert"]
    assert [m.data["recipient"] for m in messages] == ["expert", "defuser"]
    assert any(e.type == "game_event" and e.data["event"] == "bomb_defused" for e in events)
    assert events[-1].data["reason"] == "defused"


def test_full_session_exploded(tmp_path):
    reason, events = run_session(
        tmp_path,
        defuser_completions=[
            Completion(tool_calls=[ToolCall("c1", "act", {"module_id": 1, "command": "cut 1"})]),
            Completion(tool_calls=[ToolCall("c2", "act", {"module_id": 1, "command": "cut 2"})]),
            Completion(tool_calls=[ToolCall("c3", "act", {"module_id": 1, "command": "cut 4"})]),
        ],
        expert_completions=[],
    )
    assert reason == "exploded"
    assert events[-1].data["reason"] == "exploded"
    assert events[-1].round == 1
    assert any(e.type == "game_event" and e.data["event"] == "bomb_exploded" for e in events)


def test_end_session_respected(tmp_path):
    reason, events = run_session(
        tmp_path,
        defuser_completions=[
            Completion(tool_calls=[ToolCall("c1", "end_session", {"reason": "giving up"})])],
        expert_completions=[],
    )
    assert reason == "end_session"
    assert events[-1].data["reason"] == "end_session"


def test_round_cap(tmp_path):
    # Defuser only ever messages; expert always replies; 2 rounds then capped.
    reason, events = run_session(
        tmp_path,
        defuser_completions=[
            Completion(tool_calls=[ToolCall("c1", "send_message", {"text": "hm"})]),
            Completion(tool_calls=[ToolCall("c2", "send_message", {"text": "hmm"})]),
        ],
        expert_completions=[Completion(text="think!"), Completion(text="really think!")],
        max_rounds=2,
    )
    assert reason == "capped"
    assert events[-1].data["reason"] == "capped"
    assert events[-1].round == 2
