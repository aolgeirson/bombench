# Bombench Python Harness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The complete Python side of bombench — orchestrator, Defuser/Expert agents, provider layer, event log, scorer, and a fake bridge server — fully tested with no game and no LLM network calls.

**Architecture:** Per `docs/superpowers/specs/2026-06-11-bombench-design.md`. The harness talks newline-delimited JSON over TCP to a bridge (real C# mod later; a scripted fake in tests now). Two agents share a message channel routed by the orchestrator; everything that happens is appended to `events.jsonl`; scoring is a pure function over that log.

**Tech Stack:** Python 3.12, `uv` for env/deps, `pytest`, `openai` SDK (pointed at OpenRouter) + `anthropic` SDK, stdlib `tomllib`/`json`/`socket`/`dataclasses`.

**Out of scope (separate plan):** the C# Twitch Plays fork (bridge server, serializers, timer control) — blocked on TP repo recon; the oracle integration test and real-LLM smoke test, which need that mod.

**Conventions for every task:** run tests with `uv run pytest <file> -v` from the repo root `/home/laptop-main/repos/ai/bombench`. Commit after each green task. Tests must not hit the network.

---

## File Structure

```
pyproject.toml
src/bombench/
├── __init__.py        # empty
├── protocol.py        # bridge wire types: Request, Response, GameEvent, parse_line
├── events.py          # Event + EventLog (JSONL append + read)
├── game_client.py     # GameClient: TCP, request/response, event queue
├── config.py          # AgentConfig, RunConfig (TOML)
├── providers.py       # Provider ABC, ToolCall, Completion, conversions, OpenRouter/Anthropic
├── prompts.py         # DEFUSER_SYSTEM, EXPERT_SYSTEM, PROMPTS_VERSION
├── agents.py          # BaseAgent, ExpertAgent, DefuserAgent, DEFUSER_TOOLS, TurnOutcome
├── orchestrator.py    # Orchestrator round loop
├── score.py           # score_run + CLI
└── run.py             # execute_run + CLI main
tests/
├── __init__.py        # empty
├── fake_bridge.py     # FakeBomb + FakeBridgeServer (test infrastructure)
├── fake_provider.py   # FakeProvider (scripted completions)
├── test_protocol.py
├── test_events.py
├── test_fake_bridge.py
├── test_game_client.py
├── test_config.py
├── test_providers.py
├── test_agents.py
├── test_defuser.py
├── test_orchestrator.py
├── test_score.py
└── test_run_integration.py
```

**Internal message format** (provider-neutral; used in `BaseAgent.history`, converted per provider):

```
{"role": "user" | "assistant", "content": [Part, ...]}
Part = {"type": "text", "text": str}
     | {"type": "pdf", "path": str}                                   # user only
     | {"type": "tool_call", "id": str, "name": str, "args": dict}    # assistant only
     | {"type": "tool_result", "tool_call_id": str, "content": str}   # user only
Tool = {"name": str, "description": str, "input_schema": <JSON Schema>}  # Anthropic-native shape
```

---

### Task 1: Project scaffolding

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/bombench/__init__.py`, `tests/__init__.py`

- [ ] **Step 1: Write `pyproject.toml`**

```toml
[project]
name = "bombench"
version = "0.1.0"
description = "KTANE-based two-agent benchmark harness"
requires-python = ">=3.12"
dependencies = ["openai>=1.60", "anthropic>=0.40"]

[dependency-groups]
dev = ["pytest>=8"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/bombench"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

- [ ] **Step 2: Write `.gitignore`**

```gitignore
__pycache__/
*.pyc
.venv/
runs/
.pytest_cache/
```

- [ ] **Step 3: Create empty packages**

Run: `mkdir -p src/bombench tests && touch src/bombench/__init__.py tests/__init__.py`

- [ ] **Step 4: Sync and verify pytest runs**

Run: `uv sync && uv run pytest`
Expected: deps install; pytest exits with "no tests ran" (exit code 5 — that's success here).

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml .gitignore src tests uv.lock
git commit -m "chore: scaffold bombench python project"
```

---

### Task 2: Bridge wire protocol (`protocol.py`)

**Files:**
- Create: `src/bombench/protocol.py`
- Test: `tests/test_protocol.py`

- [ ] **Step 1: Write the failing tests**

```python
import json

from bombench.protocol import GameEvent, Request, Response, parse_line


def test_request_serializes_to_json_line():
    req = Request(id=7, type="act", params={"module_id": 2, "command": "cut 3"})
    assert json.loads(req.to_line()) == {"id": 7, "type": "act", "module_id": 2, "command": "cut 3"}
    assert req.to_line().endswith(b"\n")


def test_parse_line_response():
    resp = parse_line(b'{"id": 7, "ok": true, "data": {"result": "success"}}')
    assert isinstance(resp, Response)
    assert resp.id == 7 and resp.ok and resp.data["result"] == "success" and resp.error is None


def test_parse_line_error_response():
    resp = parse_line(b'{"id": 8, "ok": false, "error": "no module 9"}')
    assert isinstance(resp, Response)
    assert not resp.ok and resp.error == "no module 9" and resp.data == {}


def test_parse_line_event():
    ev = parse_line(b'{"event": "strike", "module_id": 2, "strikes": 1}')
    assert isinstance(ev, GameEvent)
    assert ev.event == "strike" and ev.data == {"module_id": 2, "strikes": 1}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_protocol.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'bombench.protocol'`

- [ ] **Step 3: Write `src/bombench/protocol.py`**

```python
"""Wire types for the TCP/JSON bridge protocol between harness and game mod."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Request:
    id: int
    type: str  # "observe" | "act" | "start_mission" | "timer" | "status"
    params: dict[str, Any] = field(default_factory=dict)

    def to_line(self) -> bytes:
        return (json.dumps({"id": self.id, "type": self.type, **self.params}) + "\n").encode()


@dataclass
class Response:
    id: int
    ok: bool
    data: dict[str, Any]
    error: str | None = None


@dataclass
class GameEvent:
    event: str  # "strike" | "module_solved" | "bomb_defused" | "bomb_exploded"
    data: dict[str, Any]


def parse_line(line: bytes) -> Response | GameEvent:
    obj = json.loads(line)
    if "event" in obj:
        return GameEvent(event=obj.pop("event"), data=obj)
    return Response(id=obj["id"], ok=obj["ok"], data=obj.get("data", {}), error=obj.get("error"))
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_protocol.py -v`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add src/bombench/protocol.py tests/test_protocol.py
git commit -m "feat: bridge wire protocol types"
```

---

### Task 3: Event log (`events.py`)

**Files:**
- Create: `src/bombench/events.py`
- Test: `tests/test_events.py`

- [ ] **Step 1: Write the failing tests**

```python
from bombench.events import EventLog


def test_emit_then_read_round_trips(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")
    log.emit("action", round=1, module_id=2, command="cut 3")
    log.emit("session_end", round=1, reason="defused")
    log.close()

    events = EventLog.read(tmp_path / "events.jsonl")
    assert [e.type for e in events] == ["action", "session_end"]
    assert events[0].round == 1
    assert events[0].data == {"module_id": 2, "command": "cut 3"}
    assert events[0].ts  # timestamp present


def test_appends_do_not_clobber(tmp_path):
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    log.emit("run_start", round=0, modules=1)
    log.close()
    log2 = EventLog(path)
    log2.emit("session_end", round=1, reason="capped")
    log2.close()
    assert len(EventLog.read(path)) == 2
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_events.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Write `src/bombench/events.py`**

```python
"""Append-only JSONL event log: the single source of truth for a run."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class Event:
    type: str
    round: int
    data: dict[str, Any]
    ts: str


class EventLog:
    def __init__(self, path: Path):
        self.path = path
        self._fh = open(path, "a", encoding="utf-8")

    def emit(self, type: str, round: int, **data: Any) -> None:
        record = {"type": type, "round": round,
                  "ts": datetime.now(timezone.utc).isoformat(), "data": data}
        self._fh.write(json.dumps(record) + "\n")
        self._fh.flush()

    def close(self) -> None:
        self._fh.close()

    @staticmethod
    def read(path: Path) -> list[Event]:
        return [
            Event(type=o["type"], round=o["round"], data=o["data"], ts=o["ts"])
            for o in (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())
        ]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_events.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/bombench/events.py tests/test_events.py
git commit -m "feat: JSONL event log"
```

---

### Task 4: Fake bridge server (`tests/fake_bridge.py`)

Test infrastructure simulating the C# mod: one deterministic Wires bomb (4 wires, correct action `cut 3`, three strikes explode) served over the real wire protocol. Pushed event lines are written **before** the triggering response, exactly as the mod will.

**Files:**
- Create: `tests/fake_bridge.py`
- Test: `tests/test_fake_bridge.py`

- [ ] **Step 1: Write the failing tests**

```python
from tests.fake_bridge import FakeBomb


def test_correct_cut_defuses():
    bomb = FakeBomb()
    result = bomb.act(1, "cut 3")
    assert result == {"result": "success", "strikes": 0, "bomb": "defused"}
    assert bomb.observe()["modules"][0]["solved"] is True


def test_wrong_cuts_strike_then_explode():
    bomb = FakeBomb()
    assert bomb.act(1, "cut 1")["result"] == "strike"
    assert bomb.act(1, "cut 2")["result"] == "strike"
    result = bomb.act(1, "cut 4")
    assert result["strikes"] == 3 and result["bomb"] == "exploded"


def test_garbage_command_rejected_without_strike():
    bomb = FakeBomb()
    result = bomb.act(1, "wiggle it")
    assert result["result"] == "rejected" and result["strikes"] == 0


def test_module_observation_shows_wires_only():
    obs = FakeBomb().observe(module_id=1)
    assert obs == {"id": 1, "type": "wires", "solved": False,
                   "wires": ["red", "blue", "yellow", "blue"]}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_fake_bridge.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'tests.fake_bridge'`

- [ ] **Step 3: Write `tests/fake_bridge.py`**

```python
"""Scripted in-process bridge: the real wire protocol, no game, no Unity.

The leakage rule applies here too: observations describe only what a human
could see. The fact that wire 3 is correct exists only inside act().
"""
from __future__ import annotations

import json
import socket
import threading
from typing import Any


class FakeBomb:
    """One 4-wire Wires module; the correct action is 'cut 3'. Three strikes explode."""

    def __init__(self):
        self.wires = ["red", "blue", "yellow", "blue"]
        self.solved = False
        self.strikes = 0
        self.timer = 300
        self.timer_running = False
        self.state = "active"  # "active" | "defused" | "exploded"

    def observe(self, module_id: int | None = None) -> dict[str, Any]:
        if module_id is None:
            return {
                "timer": self.timer, "strikes": self.strikes, "state": self.state,
                "serial": "AB3CD1", "batteries": 2,
                "indicators": [{"label": "FRK", "lit": True}], "ports": ["parallel"],
                "modules": [{"id": 1, "type": "wires", "face": "front",
                             "position": [0, 0], "solved": self.solved}],
            }
        if module_id != 1:
            raise KeyError(f"no module {module_id}")
        return {"id": 1, "type": "wires", "solved": self.solved, "wires": list(self.wires)}

    def act(self, module_id: int, command: str) -> dict[str, Any]:
        def result(kind: str, reason: str | None = None) -> dict[str, Any]:
            out: dict[str, Any] = {"result": kind, "strikes": self.strikes, "bomb": self.state}
            if reason:
                out["reason"] = reason
            return out

        if module_id != 1:
            return result("rejected", f"no module {module_id}")
        if self.solved or self.state != "active":
            return result("rejected", "module not active")
        parts = command.split()
        if len(parts) != 2 or parts[0] != "cut" or parts[1] not in {"1", "2", "3", "4"}:
            return result("rejected", "expected 'cut <1-4>'")
        if parts[1] == "3":
            self.solved = True
            self.state = "defused"
            return result("success")
        self.strikes += 1
        if self.strikes >= 3:
            self.state = "exploded"
        return result("strike")


class FakeBridgeServer:
    """Serves one FakeBomb on an ephemeral localhost port; handles one connection."""

    def __init__(self):
        self.bomb = FakeBomb()
        self._sock = socket.create_server(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        conn, _ = self._sock.accept()
        with conn, conn.makefile("rwb") as fh:
            for line in fh:
                events, resp = self._handle(json.loads(line))
                for ev in events:
                    fh.write((json.dumps(ev) + "\n").encode())
                fh.write((json.dumps(resp) + "\n").encode())
                fh.flush()

    def _handle(self, req: dict) -> tuple[list[dict], dict]:
        events: list[dict] = []
        try:
            if req["type"] == "observe":
                data = self.bomb.observe(req.get("module_id"))
            elif req["type"] == "act":
                data = self.bomb.act(req["module_id"], req["command"])
                if data["result"] == "success":
                    events.append({"event": "module_solved", "module_id": req["module_id"]})
                if data["result"] == "strike":
                    events.append({"event": "strike", "strikes": data["strikes"]})
                if data["bomb"] == "defused":
                    events.append({"event": "bomb_defused"})
                if data["bomb"] == "exploded":
                    events.append({"event": "bomb_exploded"})
            elif req["type"] == "timer":
                self.bomb.timer_running = req["running"]
                data = {"running": self.bomb.timer_running}
            elif req["type"] == "status":
                data = {"state": self.bomb.state, "strikes": self.bomb.strikes}
            else:
                return events, {"id": req["id"], "ok": False,
                                "error": f"unknown type: {req['type']}"}
            return events, {"id": req["id"], "ok": True, "data": data}
        except KeyError as e:
            return events, {"id": req["id"], "ok": False, "error": str(e)}

    def close(self) -> None:
        self._sock.close()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_fake_bridge.py -v`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add tests/fake_bridge.py tests/test_fake_bridge.py
git commit -m "feat: fake bridge server for harness tests"
```

---

### Task 5: Game client (`game_client.py`)

**Files:**
- Create: `src/bombench/game_client.py`
- Test: `tests/test_game_client.py`

- [ ] **Step 1: Write the failing tests**

```python
import pytest

from bombench.game_client import GameClient, GameError
from tests.fake_bridge import FakeBridgeServer


@pytest.fixture
def client():
    server = FakeBridgeServer()
    client = GameClient("127.0.0.1", server.port)
    yield client
    client.close()
    server.close()


def test_observe_bomb_returns_modules_and_edgework(client):
    data = client.observe()
    assert data["serial"] == "AB3CD1"
    assert data["modules"][0]["type"] == "wires"


def test_observe_module(client):
    assert client.observe(module_id=1)["wires"] == ["red", "blue", "yellow", "blue"]


def test_act_success_queues_pushed_events(client):
    data = client.act(1, "cut 3")
    assert data["result"] == "success" and data["bomb"] == "defused"
    events = client.pop_events()
    assert [e.event for e in events] == ["module_solved", "bomb_defused"]
    assert client.pop_events() == []  # drained


def test_set_timer_round_trips(client):
    client.set_timer(True)
    client.set_timer(False)
    assert client.status()["state"] == "active"


def test_bridge_error_raises(client):
    with pytest.raises(GameError):
        client.request("dance")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_game_client.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Write `src/bombench/game_client.py`**

```python
"""TCP client for the bridge protocol — the only component that knows the wire format."""
from __future__ import annotations

import socket
from typing import Any

from bombench.protocol import GameEvent, Request, parse_line


class GameError(Exception):
    """Bridge-level failure (refused request, protocol violation, lost connection)."""


class GameClient:
    def __init__(self, host: str, port: int):
        self._sock = socket.create_connection((host, port))
        self._fh = self._sock.makefile("rwb")
        self._next_id = 1
        self._events: list[GameEvent] = []

    def request(self, type: str, **params: Any) -> dict[str, Any]:
        req = Request(id=self._next_id, type=type, params=params)
        self._next_id += 1
        self._fh.write(req.to_line())
        self._fh.flush()
        while True:
            line = self._fh.readline()
            if not line:
                raise GameError("bridge connection closed")
            msg = parse_line(line)
            if isinstance(msg, GameEvent):
                self._events.append(msg)
                continue
            if msg.id != req.id:
                raise GameError(f"response id {msg.id} != request id {req.id}")
            if not msg.ok:
                raise GameError(msg.error or "bridge error")
            return msg.data

    def observe(self, module_id: int | None = None) -> dict[str, Any]:
        params = {} if module_id is None else {"module_id": module_id}
        return self.request("observe", **params)

    def act(self, module_id: int, command: str) -> dict[str, Any]:
        return self.request("act", module_id=module_id, command=command)

    def set_timer(self, running: bool) -> None:
        self.request("timer", running=running)

    def status(self) -> dict[str, Any]:
        return self.request("status")

    def pop_events(self) -> list[GameEvent]:
        events, self._events = self._events, []
        return events

    def close(self) -> None:
        self._sock.close()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_game_client.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add src/bombench/game_client.py tests/test_game_client.py
git commit -m "feat: bridge game client"
```

---

### Task 6: Run config (`config.py`)

**Files:**
- Create: `src/bombench/config.py`
- Test: `tests/test_config.py`

- [ ] **Step 1: Write the failing tests**

```python
from pathlib import Path

from bombench.config import RunConfig

SAMPLE = """\
[run]
mission = "wires_v1"
max_rounds = 20
max_actions_per_round = 10
bridge_port = 8765

[defuser]
provider = "openrouter"
model = "deepseek/deepseek-chat"

[expert]
provider = "anthropic"
model = "claude-haiku-4"
manual_pdf = "assets/manual.pdf"
"""


def test_from_toml_parses_all_sections(tmp_path):
    path = tmp_path / "run.toml"
    path.write_text(SAMPLE)
    cfg = RunConfig.from_toml(path)
    assert cfg.mission == "wires_v1"
    assert cfg.max_rounds == 20 and cfg.max_actions_per_round == 10
    assert cfg.bridge_host == "127.0.0.1"  # default
    assert cfg.bridge_port == 8765
    assert cfg.defuser.provider == "openrouter" and cfg.defuser.manual_pdf is None
    assert cfg.expert.model == "claude-haiku-4"
    assert cfg.expert.manual_pdf == Path("assets/manual.pdf")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_config.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Write `src/bombench/config.py`**

```python
"""Run configuration: one TOML file fully describes a run."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass
class AgentConfig:
    provider: str  # "openrouter" | "anthropic"
    model: str
    manual_pdf: Path | None = None


@dataclass
class RunConfig:
    mission: str
    max_rounds: int
    max_actions_per_round: int
    bridge_host: str
    bridge_port: int
    defuser: AgentConfig
    expert: AgentConfig

    @classmethod
    def from_toml(cls, path: Path) -> "RunConfig":
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        run, defuser, expert = raw["run"], raw["defuser"], raw["expert"]
        return cls(
            mission=run["mission"],
            max_rounds=run["max_rounds"],
            max_actions_per_round=run["max_actions_per_round"],
            bridge_host=run.get("bridge_host", "127.0.0.1"),
            bridge_port=run["bridge_port"],
            defuser=AgentConfig(provider=defuser["provider"], model=defuser["model"]),
            expert=AgentConfig(
                provider=expert["provider"], model=expert["model"],
                manual_pdf=Path(expert["manual_pdf"]) if "manual_pdf" in expert else None,
            ),
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_config.py -v`
Expected: 1 passed

- [ ] **Step 5: Commit**

```bash
git add src/bombench/config.py tests/test_config.py
git commit -m "feat: TOML run config"
```

---

### Task 7: Provider types and message conversions (`providers.py`, part 1)

The provider-neutral core: `ToolCall`, `Completion`, the `Provider` ABC, and pure conversion functions from the internal message format to each provider's wire shape. Conversions are where cross-provider bugs live, so they get direct tests.

**Files:**
- Create: `src/bombench/providers.py`, `tests/fake_provider.py`
- Test: `tests/test_providers.py`

- [ ] **Step 1: Write the failing tests**

```python
import json

from bombench.providers import (Completion, ToolCall, to_anthropic_messages,
                                to_openai_messages, to_openai_tools)


def test_anthropic_tool_call_and_result():
    messages = [
        {"role": "assistant", "content": [
            {"type": "tool_call", "id": "c1", "name": "act",
             "args": {"module_id": 1, "command": "cut 3"}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_call_id": "c1", "content": '{"result": "success"}'}]},
    ]
    out = to_anthropic_messages(messages)
    assert out[0] == {"role": "assistant", "content": [
        {"type": "tool_use", "id": "c1", "name": "act",
         "input": {"module_id": 1, "command": "cut 3"}}]}
    assert out[1]["content"][0]["type"] == "tool_result"
    assert out[1]["content"][0]["tool_use_id"] == "c1"


def test_anthropic_pdf_becomes_document_block(tmp_path):
    pdf = tmp_path / "manual.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    out = to_anthropic_messages([{"role": "user", "content": [
        {"type": "pdf", "path": str(pdf)}, {"type": "text", "text": "hello"}]}])
    doc = out[0]["content"][0]
    assert doc["type"] == "document" and doc["source"]["media_type"] == "application/pdf"
    assert out[0]["content"][1] == {"type": "text", "text": "hello"}


def test_openai_tool_call_and_result_roles():
    messages = [
        {"role": "assistant", "content": [
            {"type": "text", "text": "cutting now"},
            {"type": "tool_call", "id": "c1", "name": "act",
             "args": {"module_id": 1, "command": "cut 3"}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_call_id": "c1", "content": '{"result": "success"}'}]},
    ]
    out = to_openai_messages("SYSTEM", messages)
    assert out[0] == {"role": "system", "content": "SYSTEM"}
    assert out[1]["role"] == "assistant" and out[1]["content"] == "cutting now"
    assert json.loads(out[1]["tool_calls"][0]["function"]["arguments"]) == {
        "module_id": 1, "command": "cut 3"}
    assert out[2] == {"role": "tool", "tool_call_id": "c1", "content": '{"result": "success"}'}


def test_openai_tools_wrap_schema():
    tools = [{"name": "observe", "description": "look",
              "input_schema": {"type": "object", "properties": {}}}]
    assert to_openai_tools(tools) == [{"type": "function", "function": {
        "name": "observe", "description": "look",
        "parameters": {"type": "object", "properties": {}}}}]


def test_fake_provider_replays_and_records():
    from tests.fake_provider import FakeProvider
    fake = FakeProvider([Completion(text="hi", tool_calls=[ToolCall("c1", "observe", {})])])
    completion = fake.complete(system="S", messages=[], tools=None)
    assert completion.text == "hi" and completion.tool_calls[0].name == "observe"
    assert fake.calls[0]["system"] == "S"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_providers.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Write `src/bombench/providers.py`**

```python
"""Provider-neutral LLM layer.

Internal message format (BaseAgent.history):
  {"role": "user" | "assistant", "content": [part, ...]}
  part: {"type": "text", "text": str}
      | {"type": "pdf", "path": str}                                   (user only)
      | {"type": "tool_call", "id": str, "name": str, "args": dict}    (assistant only)
      | {"type": "tool_result", "tool_call_id": str, "content": str}   (user only)
Tools use the Anthropic-native shape: {"name", "description", "input_schema"}.
"""
from __future__ import annotations

import base64
import json
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class Completion:
    text: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)  # input_tokens / output_tokens


class Provider(ABC):
    @abstractmethod
    def complete(self, *, system: str, messages: list[dict],
                 tools: list[dict] | None = None) -> Completion: ...


def _pdf_base64(path: str) -> str:
    return base64.standard_b64encode(Path(path).read_bytes()).decode()


def to_anthropic_messages(messages: list[dict]) -> list[dict]:
    out = []
    for msg in messages:
        content = []
        for part in msg["content"]:
            if part["type"] == "text":
                content.append({"type": "text", "text": part["text"]})
            elif part["type"] == "pdf":
                content.append({"type": "document", "source": {
                    "type": "base64", "media_type": "application/pdf",
                    "data": _pdf_base64(part["path"])}})
            elif part["type"] == "tool_call":
                content.append({"type": "tool_use", "id": part["id"],
                                "name": part["name"], "input": part["args"]})
            elif part["type"] == "tool_result":
                content.append({"type": "tool_result", "tool_use_id": part["tool_call_id"],
                                "content": part["content"]})
        out.append({"role": msg["role"], "content": content})
    return out


def to_openai_messages(system: str, messages: list[dict]) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}]
    for msg in messages:
        if msg["role"] == "assistant":
            text = "".join(p["text"] for p in msg["content"] if p["type"] == "text")
            calls = [{"id": p["id"], "type": "function",
                      "function": {"name": p["name"], "arguments": json.dumps(p["args"])}}
                     for p in msg["content"] if p["type"] == "tool_call"]
            entry: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                entry["tool_calls"] = calls
            out.append(entry)
        else:  # user: tool results become role="tool" messages, the rest one user message
            for part in msg["content"]:
                if part["type"] == "tool_result":
                    out.append({"role": "tool", "tool_call_id": part["tool_call_id"],
                                "content": part["content"]})
            content = []
            for part in msg["content"]:
                if part["type"] == "text":
                    content.append({"type": "text", "text": part["text"]})
                elif part["type"] == "pdf":
                    content.append({"type": "file", "file": {
                        "filename": Path(part["path"]).name,
                        "file_data": f"data:application/pdf;base64,{_pdf_base64(part['path'])}"}})
            if content:
                out.append({"role": "user", "content": content})
    return out


def to_openai_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {
        "name": t["name"], "description": t["description"],
        "parameters": t["input_schema"]}} for t in tools]
```

- [ ] **Step 4: Write `tests/fake_provider.py`**

```python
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
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_providers.py -v`
Expected: 5 passed

- [ ] **Step 6: Commit**

```bash
git add src/bombench/providers.py tests/fake_provider.py tests/test_providers.py
git commit -m "feat: provider-neutral LLM types and message conversions"
```

---

### Task 8: Real providers (`providers.py`, part 2)

Thin network adapters over the tested conversions. No network in tests; only `make_provider` dispatch is unit-tested.

**Files:**
- Modify: `src/bombench/providers.py` (append)
- Test: `tests/test_providers.py` (append)

- [ ] **Step 1: Write the failing test (append to `tests/test_providers.py`)**

```python
import pytest

from bombench.providers import make_provider


def test_make_provider_rejects_unknown():
    with pytest.raises(ValueError, match="unknown provider"):
        make_provider("watson", "elementary-1")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_providers.py::test_make_provider_rejects_unknown -v`
Expected: FAIL — `ImportError: cannot import name 'make_provider'`

- [ ] **Step 3: Append to `src/bombench/providers.py`**

```python
class OpenRouterProvider(Provider):
    """Default route: any model via OpenRouter's OpenAI-compatible API."""

    def __init__(self, model: str, api_key: str | None = None):
        from openai import OpenAI
        self.model = model
        self.client = OpenAI(base_url="https://openrouter.ai/api/v1",
                             api_key=api_key or os.environ["OPENROUTER_API_KEY"])

    def complete(self, *, system, messages, tools=None) -> Completion:
        kwargs: dict[str, Any] = {"model": self.model,
                                  "messages": to_openai_messages(system, messages)}
        if tools:
            kwargs["tools"] = to_openai_tools(tools)
        resp = self.client.chat.completions.create(**kwargs)
        msg = resp.choices[0].message
        calls = [ToolCall(id=c.id, name=c.function.name, args=json.loads(c.function.arguments))
                 for c in (msg.tool_calls or [])]
        return Completion(text=msg.content, tool_calls=calls,
                          usage={"input_tokens": resp.usage.prompt_tokens,
                                 "output_tokens": resp.usage.completion_tokens})


class AnthropicProvider(Provider):
    """Side route: Anthropic SDK direct (no OpenRouter fee on frontier models)."""

    def __init__(self, model: str, api_key: str | None = None):
        import anthropic
        self.model = model
        self.client = anthropic.Anthropic(api_key=api_key)  # env ANTHROPIC_API_KEY fallback

    def complete(self, *, system, messages, tools=None) -> Completion:
        kwargs: dict[str, Any] = {"model": self.model, "max_tokens": 4096,
                                  "system": system,
                                  "messages": to_anthropic_messages(messages)}
        if tools:
            kwargs["tools"] = tools  # already Anthropic-native
        resp = self.client.messages.create(**kwargs)
        text = "".join(b.text for b in resp.content if b.type == "text")
        calls = [ToolCall(id=b.id, name=b.name, args=b.input)
                 for b in resp.content if b.type == "tool_use"]
        return Completion(text=text or None, tool_calls=calls,
                          usage={"input_tokens": resp.usage.input_tokens,
                                 "output_tokens": resp.usage.output_tokens})


def make_provider(provider: str, model: str) -> Provider:
    if provider == "openrouter":
        return OpenRouterProvider(model)
    if provider == "anthropic":
        return AnthropicProvider(model)
    raise ValueError(f"unknown provider: {provider}")
```

- [ ] **Step 4: Run all provider tests to verify they pass**

Run: `uv run pytest tests/test_providers.py -v`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add src/bombench/providers.py tests/test_providers.py
git commit -m "feat: OpenRouter and Anthropic provider adapters"
```

---

### Task 9: Prompts, BaseAgent, ExpertAgent

**Files:**
- Create: `src/bombench/prompts.py`, `src/bombench/agents.py`
- Test: `tests/test_agents.py`

- [ ] **Step 1: Write the failing tests**

```python
from pathlib import Path

from bombench.agents import ExpertAgent
from bombench.events import EventLog
from bombench.prompts import EXPERT_SYSTEM
from bombench.providers import Completion
from tests.fake_provider import FakeProvider


def make_expert(tmp_path, completions, manual: Path | None = None):
    log = EventLog(tmp_path / "events.jsonl")
    provider = FakeProvider(completions)
    return ExpertAgent("expert", provider, EXPERT_SYSTEM, log, manual_pdf=manual), provider, log


def test_respond_returns_text_and_grows_history(tmp_path):
    expert, provider, log = make_expert(
        tmp_path, [Completion(text="Cut the third wire.", usage={"input_tokens": 10, "output_tokens": 5})])
    reply = expert.respond("Four wires: red blue yellow blue.", round=1)
    assert reply == "Cut the third wire."
    assert [m["role"] for m in expert.history] == ["user", "assistant"]
    log.close()
    events = EventLog.read(tmp_path / "events.jsonl")
    assert events[0].type == "llm_call"
    assert events[0].data == {"agent": "expert", "usage": {"input_tokens": 10, "output_tokens": 5}}


def test_manual_pdf_attached_exactly_once(tmp_path):
    pdf = tmp_path / "manual.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    expert, provider, log = make_expert(
        tmp_path, [Completion(text="a"), Completion(text="b")], manual=pdf)
    expert.respond("first", round=1)
    expert.respond("second", round=2)
    first_parts = [p["type"] for p in expert.history[0]["content"]]
    third_parts = [p["type"] for p in expert.history[2]["content"]]
    assert first_parts == ["pdf", "text"]
    assert third_parts == ["text"]
    log.close()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_agents.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Write `src/bombench/prompts.py`**

```python
"""Versioned system prompts. Bump PROMPTS_VERSION on any change."""

PROMPTS_VERSION = "v1"

DEFUSER_SYSTEM = """\
You are the Defuser in a two-person bomb defusal exercise based on the game
'Keep Talking and Nobody Explodes'. You can see and operate the bomb; your
partner (the Expert) has the defusal manual but cannot see the bomb.

You interact only through tools:
- observe: look at the bomb (no module_id) or at one module (with module_id).
- act: perform a command on a module, e.g. module_id=1, command='cut 3'.
- send_message: send text to the Expert and wait for their reply.
- end_session: end the exercise (done, or giving up). This is your call alone.

A wrong action causes a strike; three strikes detonate the bomb. The Expert
only knows what you tell them, so describe what you see precisely. The bomb
timer is paused while you think."""

EXPERT_SYSTEM = """\
You are the Expert in a two-person bomb defusal exercise based on the game
'Keep Talking and Nobody Explodes'. The bomb defusal manual is attached as a
PDF. Your partner (the Defuser) can see and touch the bomb; you cannot.

Each message you receive is from the Defuser. Find the manual section that
applies, work out the correct procedure from what they tell you, and reply
with clear, unambiguous instructions. If the manual needs information you
don't have (serial number, batteries, indicators...), ask for exactly what
you need. Your entire reply is sent to the Defuser verbatim."""
```

- [ ] **Step 4: Write `src/bombench/agents.py` (BaseAgent + ExpertAgent for now)**

```python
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
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_agents.py -v`
Expected: 2 passed

- [ ] **Step 6: Commit**

```bash
git add src/bombench/prompts.py src/bombench/agents.py tests/test_agents.py
git commit -m "feat: prompts, BaseAgent, ExpertAgent"
```

---

### Task 10: DefuserAgent

**Files:**
- Modify: `src/bombench/agents.py` (append)
- Test: `tests/test_defuser.py`

- [ ] **Step 1: Write the failing tests**

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_defuser.py -v`
Expected: FAIL — `ImportError: cannot import name 'DefuserAgent'`

- [ ] **Step 3: Append to `src/bombench/agents.py`**

Add imports at the top of the file:

```python
import json
from dataclasses import dataclass

from bombench.game_client import GameClient
```

Append:

```python
DEFUSER_TOOLS = [
    {"name": "observe",
     "description": "Look at the bomb. Without module_id: the full bomb (timer, strikes, "
                    "edgework, module list). With module_id: that module's visible state.",
     "input_schema": {"type": "object", "properties": {
         "module_id": {"type": "integer",
                       "description": "Module to inspect; omit for the whole bomb."}}}},
    {"name": "act",
     "description": "Execute a command on a module, e.g. command='cut 3'. Wrong actions "
                    "cause strikes; three strikes detonate the bomb.",
     "input_schema": {"type": "object", "properties": {
         "module_id": {"type": "integer"}, "command": {"type": "string"}},
         "required": ["module_id", "command"]}},
    {"name": "send_message",
     "description": "Send a message to the Expert and wait for their reply. Ends your turn.",
     "input_schema": {"type": "object", "properties": {"text": {"type": "string"}},
                      "required": ["text"]}},
    {"name": "end_session",
     "description": "End the session (finished, or giving up). This is your call alone.",
     "input_schema": {"type": "object", "properties": {"reason": {"type": "string"}},
                      "required": ["reason"]}},
]


@dataclass
class TurnOutcome:
    kind: str  # "message" | "end_session" | "capped" | "game_over"
    text: str | None = None


class DefuserAgent(BaseAgent):
    """Plays the bomb through tool calls; owns the inner observe/act loop."""

    def __init__(self, name: str, provider: Provider, system_prompt: str, log: EventLog,
                 game: GameClient, max_actions_per_round: int):
        super().__init__(name, provider, system_prompt, log)
        self.game = game
        self.max_actions = max_actions_per_round

    def take_turn(self, expert_message: str | None, round: int) -> TurnOutcome:
        text = (f"Message from Expert:\n{expert_message}" if expert_message
                else "No message from the Expert. Observe the bomb and proceed.")
        self.history.append({"role": "user", "content": [{"type": "text", "text": text}]})
        actions = 0
        while True:
            completion = self._complete(round, tools=DEFUSER_TOOLS)
            if not completion.tool_calls:
                # Plain text goes nowhere; nudge once and count it against the cap
                # so a tool-less model can't loop forever.
                actions += 1
                if actions >= self.max_actions:
                    return TurnOutcome("capped")
                self.history.append({"role": "user", "content": [{"type": "text",
                    "text": "Use a tool. To talk to the Expert, call send_message."}]})
                continue
            results: list[dict] = []
            outcome: TurnOutcome | None = None
            for call in completion.tool_calls:
                if call.name == "send_message":
                    outcome = TurnOutcome("message", call.args["text"])
                    results.append({"type": "tool_result", "tool_call_id": call.id,
                                    "content": "sent"})
                elif call.name == "end_session":
                    outcome = TurnOutcome("end_session", call.args.get("reason", ""))
                    results.append({"type": "tool_result", "tool_call_id": call.id,
                                    "content": "session ended"})
                elif call.name == "observe":
                    data = self.game.observe(call.args.get("module_id"))
                    self.log.emit("observation", round=round,
                                  module_id=call.args.get("module_id"), data=data)
                    results.append({"type": "tool_result", "tool_call_id": call.id,
                                    "content": json.dumps(data)})
                elif call.name == "act":
                    actions += 1
                    self.log.emit("action", round=round,
                                  module_id=call.args["module_id"],
                                  command=call.args["command"])
                    self.game.set_timer(True)
                    data = self.game.act(call.args["module_id"], call.args["command"])
                    self.game.set_timer(False)
                    self.log.emit("action_result", round=round, **data)
                    results.append({"type": "tool_result", "tool_call_id": call.id,
                                    "content": json.dumps(data)})
                    if data.get("bomb") in ("defused", "exploded"):
                        outcome = TurnOutcome("game_over", data["bomb"])
                else:
                    results.append({"type": "tool_result", "tool_call_id": call.id,
                                    "content": f"unknown tool: {call.name}"})
            self.history.append({"role": "user", "content": results})
            if outcome:
                return outcome
            if actions >= self.max_actions:
                return TurnOutcome("capped")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_defuser.py -v`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add src/bombench/agents.py tests/test_defuser.py
git commit -m "feat: DefuserAgent tool loop"
```

**Amendments (from Task 7/9 code reviews — both providers require role alternation; Anthropic rejects empty content):**

1. In `BaseAgent._complete`, guard against empty assistant content (a Completion with no text and no tool calls). After building `parts`, before appending to history:

```python
        if not parts:
            parts.append({"type": "text", "text": "(no response)"})
```

2. Add a `_append_user_text` helper to `DefuserAgent` and use it both for the turn-opening text and the nudge (replacing both direct `self.history.append({"role": "user", ...})` calls in `take_turn`):

```python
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
```

3. Update the invariant comment in `to_openai_messages` (providers.py) to match: internal user messages may mix tool_results and text, but tool_result parts always come first, so the two-pass emit preserves order:

```python
            # Internal user messages put tool_result parts before any text/pdf
            # parts, so emitting all tool messages first preserves order.
```

4. Extra test in `tests/test_defuser.py` — after a capped turn, the next turn must not create consecutive user messages:

```python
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
```

Expected test count for the task becomes 7 passed.

5. (Second review round) Once `outcome` is set inside the tool-call loop, later calls in the same completion must NOT execute — but each still gets a synthetic tool_result so provider APIs see a result for every call:

```python
            for call in completion.tool_calls:
                if outcome:
                    results.append({"type": "tool_result", "tool_call_id": call.id,
                                    "content": "skipped: turn already ended"})
                    continue
                ...
```

   With test (8th):

```python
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
```

Expected test count for the task becomes 8 passed.

---

### Task 11: Orchestrator

**Files:**
- Create: `src/bombench/orchestrator.py`
- Test: `tests/test_orchestrator.py`

- [ ] **Step 1: Write the failing tests**

```python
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
    assert any(e.type == "game_event" and e.data["event"] == "bomb_defused" for e in events)
    assert events[-1].data["reason"] == "defused"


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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_orchestrator.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Write `src/bombench/orchestrator.py`**

```python
"""Round loop: routes messages between agents, enforces caps, ends the session."""
from __future__ import annotations

from bombench.agents import DefuserAgent, ExpertAgent
from bombench.config import RunConfig
from bombench.events import EventLog
from bombench.game_client import GameClient


class Orchestrator:
    def __init__(self, game: GameClient, defuser: DefuserAgent, expert: ExpertAgent,
                 log: EventLog, config: RunConfig):
        self.game = game
        self.defuser = defuser
        self.expert = expert
        self.log = log
        self.config = config

    def run(self) -> str:
        bomb = self.game.observe()
        self.log.emit("run_start", round=0, mission=self.config.mission,
                      modules=len(bomb["modules"]))
        self.game.set_timer(False)
        expert_message: str | None = None
        reason = "capped"
        round = 0
        for round in range(1, self.config.max_rounds + 1):
            outcome = self.defuser.take_turn(expert_message, round)
            for ev in self.game.pop_events():
                self.log.emit("game_event", round=round, event=ev.event, **ev.data)
            if outcome.kind == "game_over":
                reason = outcome.text  # "defused" | "exploded"
                break
            if outcome.kind == "end_session":
                reason = "end_session"
                break
            if outcome.kind == "capped":
                expert_message = None
                continue
            # outcome.kind == "message"
            self.log.emit("message", round=round, sender="defuser", recipient="expert",
                          text=outcome.text)
            expert_message = self.expert.respond(outcome.text, round)
            self.log.emit("message", round=round, sender="expert", recipient="defuser",
                          text=expert_message)
        self.log.emit("session_end", round=round, reason=reason)
        return reason
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_orchestrator.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add src/bombench/orchestrator.py tests/test_orchestrator.py
git commit -m "feat: orchestrator round loop"
```

---

### Task 12: Scorer (`score.py`)

**Files:**
- Create: `src/bombench/score.py`
- Test: `tests/test_score.py`

- [ ] **Step 1: Write the failing golden tests**

```python
from bombench.events import EventLog
from bombench.score import score_run


def write_fixture(tmp_path, *, end, strikes, solved, total=1):
    log = EventLog(tmp_path / "events.jsonl")
    log.emit("run_start", round=0, mission="wires_v1", modules=total)
    for i in range(strikes):
        log.emit("action_result", round=1, result="strike", strikes=i + 1, bomb="active")
    for i in range(solved):
        log.emit("game_event", round=1, event="module_solved", module_id=i + 1)
    log.emit("session_end", round=1, reason=end)
    log.close()
    return tmp_path


def test_clean_defusal_scores_100(tmp_path):
    run_dir = write_fixture(tmp_path, end="defused", strikes=0, solved=1)
    assert score_run(run_dir) == {"score": 100, "end": "defused", "strikes": 0,
                                  "solved_modules": 1, "total_modules": 1}


def test_defusal_with_strikes_penalized(tmp_path):
    run_dir = write_fixture(tmp_path, end="defused", strikes=2, solved=1)
    assert score_run(run_dir)["score"] == 80


def test_explosion_partial_credit(tmp_path):
    run_dir = write_fixture(tmp_path, end="exploded", strikes=3, solved=1, total=2)
    # 1/2 * 50 - 5*3 = 10
    assert score_run(run_dir)["score"] == 10


def test_capped_run_no_progress(tmp_path):
    run_dir = write_fixture(tmp_path, end="capped", strikes=1, solved=0, total=2)
    assert score_run(run_dir)["score"] == -5


def test_any_defusal_beats_any_failure(tmp_path):
    # Worst defusal (3 strikes... impossible in-game, but formula-wise: 70)
    # still beats best failure (all-but-defused: 50).
    defused = write_fixture(tmp_path / "a", end="defused", strikes=2, solved=1)
    (tmp_path / "b").mkdir()
    failed = write_fixture(tmp_path / "b", end="capped", strikes=0, solved=2, total=2)
    assert score_run(defused)["score"] > score_run(failed)["score"]
```

Note: `write_fixture(tmp_path / "a", ...)` needs the directory to exist — create both subdirs with `mkdir()` before calling, i.e. the final test begins with `(tmp_path / "a").mkdir()`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_score.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Write `src/bombench/score.py`**

```python
"""Derive metrics from a run directory. Scoring is a pure function over events.jsonl.

Interim headline (constants below are THE place to change it):
  defused:                  100 - 10*strikes
  exploded/capped/ended:    (solved/total)*50 - 5*strikes
Any defusal outscores any failure; partial progress counts; strikes hurt.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from bombench.events import EventLog

DEFUSED_BASE = 100
DEFUSED_STRIKE_PENALTY = 10
FAILED_MAX = 50
FAILED_STRIKE_PENALTY = 5


def score_run(run_dir: Path) -> dict:
    events = EventLog.read(run_dir / "events.jsonl")
    total = next(e.data["modules"] for e in events if e.type == "run_start")
    end = next(e.data["reason"] for e in events if e.type == "session_end")
    strikes = sum(1 for e in events
                  if e.type == "action_result" and e.data["result"] == "strike")
    solved = sum(1 for e in events
                 if e.type == "game_event" and e.data["event"] == "module_solved")
    if end == "defused":
        score = DEFUSED_BASE - DEFUSED_STRIKE_PENALTY * strikes
    else:
        score = solved / total * FAILED_MAX - FAILED_STRIKE_PENALTY * strikes
    return {"score": score, "end": end, "strikes": strikes,
            "solved_modules": solved, "total_modules": total}


def main() -> None:
    print(json.dumps(score_run(Path(sys.argv[1])), indent=2))


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_score.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add src/bombench/score.py tests/test_score.py
git commit -m "feat: scorer with composite interim headline"
```

---

### Task 13: Run entrypoint + end-to-end integration test

**Files:**
- Create: `src/bombench/run.py`
- Test: `tests/test_run_integration.py`

- [ ] **Step 1: Write the failing integration test**

```python
import json

from bombench.config import RunConfig
from bombench.providers import Completion, ToolCall
from bombench.run import execute_run
from tests.fake_bridge import FakeBridgeServer
from tests.fake_provider import FakeProvider

CONFIG_TEMPLATE = """\
[run]
mission = "wires_v1"
max_rounds = 10
max_actions_per_round = 10
bridge_port = {port}

[defuser]
provider = "openrouter"
model = "test-defuser"

[expert]
provider = "anthropic"
model = "test-expert"
"""


def test_full_run_produces_artifacts_and_score(tmp_path):
    server = FakeBridgeServer()
    config_path = tmp_path / "run.toml"
    config_path.write_text(CONFIG_TEMPLATE.format(port=server.port))
    config = RunConfig.from_toml(config_path)
    run_dir = tmp_path / "runs" / "test-run"

    defuser = FakeProvider([
        Completion(tool_calls=[ToolCall("c1", "observe", {})]),
        Completion(tool_calls=[ToolCall("c2", "send_message",
                                        {"text": "4 wires: red blue yellow blue"})]),
        Completion(tool_calls=[ToolCall("c3", "act", {"module_id": 1, "command": "cut 3"})]),
    ])
    expert = FakeProvider([Completion(text="Cut the third wire.")])

    result = execute_run(config, config_path, run_dir, defuser, expert)
    server.close()

    assert result["score"] == 100 and result["end"] == "defused"
    assert (run_dir / "config.toml").read_text() == config_path.read_text()
    assert (run_dir / "events.jsonl").exists()
    for name in ("defuser", "expert"):
        history = json.loads((run_dir / "transcripts" / f"{name}.json").read_text())
        assert isinstance(history, list) and history
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_run_integration.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'bombench.run'`

- [ ] **Step 3: Write `src/bombench/run.py`**

```python
"""Run entrypoint: config -> self-contained run directory -> score.

Usage: uv run python -m bombench.run <config.toml>
Assumes the game-side bridge is already listening (real mod or fake).
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from bombench.agents import DefuserAgent, ExpertAgent
from bombench.config import RunConfig
from bombench.events import EventLog
from bombench.game_client import GameClient
from bombench.orchestrator import Orchestrator
from bombench.prompts import DEFUSER_SYSTEM, EXPERT_SYSTEM
from bombench.providers import Provider, make_provider
from bombench.score import score_run


def execute_run(config: RunConfig, config_path: Path, run_dir: Path,
                defuser_provider: Provider, expert_provider: Provider) -> dict:
    run_dir.mkdir(parents=True)
    shutil.copy(config_path, run_dir / "config.toml")
    log = EventLog(run_dir / "events.jsonl")
    game = GameClient(config.bridge_host, config.bridge_port)
    defuser = DefuserAgent("defuser", defuser_provider, DEFUSER_SYSTEM, log,
                           game, config.max_actions_per_round)
    expert = ExpertAgent("expert", expert_provider, EXPERT_SYSTEM, log,
                         manual_pdf=config.expert.manual_pdf)
    try:
        Orchestrator(game, defuser, expert, log, config).run()
    finally:
        transcripts = run_dir / "transcripts"
        transcripts.mkdir(exist_ok=True)
        for agent in (defuser, expert):
            (transcripts / f"{agent.name}.json").write_text(
                json.dumps(agent.history, indent=2), encoding="utf-8")
        log.close()
        game.close()
    return score_run(run_dir)


def main() -> None:
    config_path = Path(sys.argv[1])
    config = RunConfig.from_toml(config_path)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
    run_dir = Path("runs") / f"{stamp}_{config.mission}_{config.defuser.model.replace('/', '-')}"
    result = execute_run(
        config, config_path, run_dir,
        make_provider(config.defuser.provider, config.defuser.model),
        make_provider(config.expert.provider, config.expert.model))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run the full suite to verify everything passes**

Run: `uv run pytest -v`
Expected: all tests pass (≈30), zero network calls, under ~10 seconds.

- [ ] **Step 5: Commit**

```bash
git add src/bombench/run.py tests/test_run_integration.py
git commit -m "feat: run entrypoint and end-to-end integration test"
```

---

## Self-Review Notes

- **Spec coverage:** turn protocol, asymmetry, caps (`capped` as scored outcome), event-log-as-truth, scorer formula, provider routes, PDF-once delivery, transcripts, config-copy reproducibility — all covered. *Not* covered here by design: C# mod, oracle test, real-LLM smoke test, `ktane.log` archiving, batch aggregation (each lands with the mod plan or after first real runs).
- **Type consistency:** `TurnOutcome(kind, text)`; `emit(type, round, **data)`; `Completion(text, tool_calls, usage)`; constructor orders `BaseAgent(name, provider, system_prompt, log)` → subclasses append their extras; `act` result dict keys `result/strikes/bomb[/reason]` — consistent across Tasks 4, 5, 10, 11, 12.
- **Known simplifications (deliberate):** no `start_mission` call (fake serves one bomb; mission setup is a mod-plan concern); no LLM retry/backoff yet (spec's API-error policy lands when real providers are first exercised — noted for the mod-phase plan); nudge-counts-as-action keeps the cap as the single loop bound.
