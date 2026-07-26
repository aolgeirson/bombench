import pytest

from bombench.agents import DefuserAgent, ExpertAgent
from bombench.config import AgentConfig, RunConfig
from bombench.errors import InfrastructureError
from bombench.events import EventLog
from bombench.game_client import GameClient, GameError
from bombench.orchestrator import Orchestrator
from bombench.prompts import DEFUSER_SYSTEM, EXPERT_SYSTEM
from bombench.providers import Completion, ToolCall
from bombench.score import score_run
from tests.fake_bridge import FakeBridgeServer
from tests.fake_provider import FakeProvider


def make_config(max_rounds=10, mission="1*Wires"):
    return RunConfig(mission=mission, max_rounds=max_rounds, max_actions_per_round=10,
                     bridge_host="127.0.0.1", bridge_port=0,
                     defuser=AgentConfig("openrouter", "test"),
                     expert=AgentConfig("anthropic", "test"))


def run_session(tmp_path, defuser_completions, expert_completions, max_rounds=10,
                mission="1*Wires"):
    server = FakeBridgeServer()
    game = GameClient("127.0.0.1", server.port)
    log = EventLog(tmp_path / "events.jsonl")
    config = make_config(max_rounds, mission)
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


def test_run_launches_mission_via_dmg_and_logs_composition(tmp_path):
    # The DMG spec flows through start_mission: a 3-module spec spawns 3 modules
    # and the generated composition is recorded in run_start for reproducibility.
    reason, events = run_session(
        tmp_path,
        defuser_completions=[
            Completion(tool_calls=[ToolCall("c1", "end_session", {"reason": "peek"})])],
        expert_completions=[],
        mission="1*Wires 1*BigButton 1*Keypad",
    )
    assert reason == "end_session"
    run_start = next(e for e in events if e.type == "run_start")
    assert run_start.data["mission"] == "1*Wires 1*BigButton 1*Keypad"
    assert run_start.data["modules"] == 3
    composition = run_start.data["composition"]
    assert [m["type"] for m in composition] == ["wires", "button", "keypad"]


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


def test_bridge_loss_emits_aborted_session_end(tmp_path):
    server = FakeBridgeServer()
    game = GameClient("127.0.0.1", server.port)
    log = EventLog(tmp_path / "events.jsonl")
    config = make_config(10)
    defuser = DefuserAgent(
        "defuser",
        FakeProvider([
            Completion(tool_calls=[ToolCall("c1", "act", {"module_id": 1, "command": "cut 1"})]),
            Completion(tool_calls=[ToolCall("c2", "act", {"module_id": 1, "command": "cut 2"})]),
        ]),
        DEFUSER_SYSTEM, log, game, config.max_actions_per_round,
    )
    expert = ExpertAgent("expert", FakeProvider([]), EXPERT_SYSTEM, log)
    # First act succeeds (strike); second act simulates bridge loss -> GameError.
    orig_act = game.act
    state = {"calls": 0}

    def failing_act(module_id, command):
        state["calls"] += 1
        if state["calls"] == 2:
            raise GameError("bridge connection closed")
        return orig_act(module_id, command)

    game.act = failing_act  # type: ignore[method-assign]
    reason = Orchestrator(game, defuser, expert, log, config).run()
    log.close()
    game.close()
    server.close()
    events = EventLog.read(tmp_path / "events.jsonl")
    assert reason == "aborted"
    assert events[-1].type == "session_end"
    assert events[-1].data["reason"] == "aborted"
    assert isinstance(GameError("x"), InfrastructureError)


def test_aborted_run_excluded_from_score(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")
    log.emit("run_start", round=0, mission="wires_v1", modules=2)
    log.emit("action", round=1, module_id=1, command="cut 1")
    log.emit("action_result", round=1, result="strike", strikes=1, bomb="active")
    log.emit("session_end", round=1, reason="aborted")
    log.close()
    result = score_run(tmp_path)
    assert result["end"] == "aborted"
    assert result["score"] is None
    assert result["strikes"] == 1
    assert result["total_modules"] == 2


def test_non_infra_exception_still_propagates(tmp_path):
    class BoomProvider(FakeProvider):
        def complete(self, *, system, messages, tools=None):
            raise RuntimeError("not infrastructure")

    server = FakeBridgeServer()
    game = GameClient("127.0.0.1", server.port)
    log = EventLog(tmp_path / "events.jsonl")
    config = make_config(10)
    defuser = DefuserAgent("defuser", BoomProvider([]), DEFUSER_SYSTEM, log, game,
                           config.max_actions_per_round)
    expert = ExpertAgent("expert", FakeProvider([]), EXPERT_SYSTEM, log)
    with pytest.raises(RuntimeError):
        Orchestrator(game, defuser, expert, log, config).run()
    game.close()
    server.close()
    events = EventLog.read(tmp_path / "events.jsonl")
    assert not any(e.type == "session_end" and e.data["reason"] == "aborted"
                   for e in events)
