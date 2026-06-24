# Bombench C# Bridge Mod Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The game-side bridge mod — a fork of Twitch Plays KTANE (vendored at `./KtaneTwitchPlays`) that swaps the IRC transport for a localhost TCP/JSON bridge speaking the harness wire contract — plus the harness-side `start_mission` support, multi-module fake bridge, and the deterministic live interaction suite that validates the seam.

**Architecture:** Per `docs/superpowers/specs/2026-06-23-bombench-csharp-mod-design.md`. The bridge is a request/response dispatcher split into a **Unity-free POCO core** (parse, dispatch, framing, act-result-from-deltas, serializer shaping — unit-tested with NUnit) behind an `IBombView` seam, and a thin **Unity adapter** (transport, live-state reads, command routing, DMG launch — validated by a live scripted-player suite). `act` drives the module's `ComponentSolver.RespondToCommand` coroutine; the rest are direct queries.

**Tech Stack:** C# — mod targets net35 (references KTANE game DLLs via `$(GameFolder)`); POCO core + NUnit test project target net8.0, referencing only Newtonsoft.Json. Newtonsoft.Json v6 (mod) / v13 (tests). Python 3.12 + `uv` + `pytest` (harness). Dynamic Mission Generator (DMG) for bomb launch (UI-driven).

## Global Constraints

- **TP is local and buildable.** Source at `./KtaneTwitchPlays` (full Unity project). C# is built in Unity by the human on request; the POCO core + NUnit project build standalone with `dotnet test`. API references cite real symbols (`file:line`) in that checkout.
- **Two-layer test architecture.** (1) C# POCO core under NUnit (fast, no game). (2) Python harness under pytest vs `fake_bridge` (fast, no game). (3) A deterministic, env-gated **live interaction suite** (scripted-player, no LLM) is the only thing that exercises the Unity adapter. Don't use LLMs to validate bridge code — it conflates model ability with code bugs.
- **Preserve untouched surfaces.** Keep `OnMessageReceived` (`IRCConnection.cs:1088`, `Func<IRCMessage,IEnumerator>`) and `SendMessage` (`IRCConnection.cs:695`) signatures, all `ComponentSolver` subclasses, every GameObject. No Unity-editor asset-bundle rebuild.
- **POCO discipline.** Files under `Bridge/Core/` must NOT `using UnityEngine;` or reference `Assembly-CSharp` types — they compile into the NUnit project. Anything Unity-bound lives under `Bridge/Unity/`.
- **Leakage allowlist.** Every serializer emits a fixed, documented field set; a field not on the list cannot appear. Guarded by NUnit allowlist tests, Python fixtures, and the live suite's value cross-check.
- **Python tasks** follow TDD, run `uv run pytest <file> -v` from repo root, must not hit the network (the live suite is env-gated and skipped by default), and commit after each green task.
- **Wire contract** (`src/bombench/protocol.py`, `game_client.py`, `tests/fake_bridge.py`): one JSON object per line; request `{"id","type",...params}`; response `{"id","ok","data"?,"error"?}`; event `{"event",...data}`. Act result: `{"result":"success"|"strike"|"rejected","strikes":int,"bomb":"active"|"defused"|"exploded","reason"?:str}`. Event names: `module_solved`, `strike`, `bomb_defused`, `bomb_exploded`, written **before** the triggering response.

---

## File Structure

**Harness side (this repo, Python):**
```
src/bombench/game_client.py        # MODIFY: start_mission()
tests/fake_bridge.py               # MODIFY: multi-module bombs from a spec; start_mission
tests/test_game_client.py          # MODIFY: start_mission round-trip
tests/test_fake_bridge.py          # MODIFY: Button/Keypad act; mission build
tests/test_leakage.py              # CREATE: allowlist fixtures (wires/button/keypad/bomb)
tests/scripted_player.py           # CREATE: no-LLM known-solution player
tests/test_scripted_player.py      # CREATE: player drives fake bridge to defusal
tests/test_live_bridge.py          # CREATE: env-gated live interaction suite
```

**Game side (`./KtaneTwitchPlays`, C#):**
```
TwitchPlaysAssembly/Src/
├── Helpers/IRCConnection.cs            # MODIFY: TcpListener + newline-JSON; drop SSL/PING
├── Bridge/Core/                        # POCO — compiled into BOTH the mod and the test project
│   ├── IBombView.cs                     #   interface + DTOs (BombInfo, ModuleView, ActSnapshot)
│   ├── Protocol.cs                      #   parse request line; frame response/event lines
│   ├── ActResult.cs                     #   pure delta -> result dict
│   ├── Serializers.cs                   #   DTO -> allowlisted JObject
│   └── Dispatcher.cs                    #   route by type; events-before-response; act coroutine
└── Bridge/Unity/
    ├── BridgeServer.cs                  # MonoBehaviour pump (Update); outbound writer
    ├── UnityBombView.cs                 # IBombView over TwitchGame/TwitchBomb/components
    └── MissionLauncher.cs               # DMG UI launch
BridgeCore.Tests/                        # NEW standalone NUnit project (links Bridge/Core/*.cs)
├── BridgeCore.Tests.csproj
├── FakeBombView.cs                      # in-memory IBombView test double
├── ProtocolTests.cs · ActResultTests.cs · SerializerTests.cs · DispatcherTests.cs
docs/bridge-mod/HANDOFF.md               # (this repo) build + live-verification record
```

---

## PART A — Harness side (Python, TDD)

### Task A1: `start_mission` protocol support

**Files:** Modify `src/bombench/game_client.py`, `tests/fake_bridge.py`; Test `tests/test_game_client.py`.

**Interfaces:**
- Consumes: `GameClient.request(type, **params)`, `FakeBridgeServer`.
- Produces: `GameClient.start_mission(spec: str) -> dict` returning `{"modules": [{"id","type",...}]}`.

- [ ] **Step 1: Failing test** (append to `tests/test_game_client.py`)

```python
def test_start_mission_returns_composition(client):
    data = client.start_mission("1*Wires time:5:00")
    assert [m["type"] for m in data["modules"]] == ["wires"]
    assert data["modules"][0]["id"] == 1
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_game_client.py::test_start_mission_returns_composition -v`
Expected: FAIL — `AttributeError: 'GameClient' object has no attribute 'start_mission'`

- [ ] **Step 3: Add the client method** (`src/bombench/game_client.py`, after `act`)

```python
    def start_mission(self, spec: str) -> dict[str, Any]:
        return self.request("start_mission", spec=spec)
```

- [ ] **Step 4: Minimal fake-bridge handler** (`tests/fake_bridge.py`, in `_handle` before the `else`)

```python
            elif req["type"] == "start_mission":
                data = self.bomb.start_mission(req["spec"])
```

And on `FakeBomb` (temporary single-Wires; Task A2 generalizes it):

```python
    def start_mission(self, spec: str) -> dict[str, Any]:
        return {"modules": [{"id": 1, "type": "wires", "face": "front",
                             "position": [0, 0], "solved": self.solved}]}
```

- [ ] **Step 5: Run to verify it passes**

Run: `uv run pytest tests/test_game_client.py -v`
Expected: 6 passed (existing 5 + new 1)

- [ ] **Step 6: Commit**

```bash
git add src/bombench/game_client.py tests/fake_bridge.py tests/test_game_client.py
git commit -m "feat: start_mission protocol support"
```

---

### Task A2: Multi-module fake bridge from a mission spec

Generalize `FakeBomb` to a set of modules built from a mission spec, each with its own visible-state serializer and `act` semantics — the harness's fast double. Three strikes explode; all-solved defuses.

**Files:** Modify `tests/fake_bridge.py`; Test `tests/test_fake_bridge.py`.

**Interfaces:**
- Produces: `FakeBomb(spec: str)` building modules of `wires`|`button`|`keypad`; per-module `observe(module_id)`, `act(module_id, command)`; bomb-level `observe()`; `start_mission(spec)`.

- [ ] **Step 1: Failing tests** (replace body of `tests/test_fake_bridge.py`)

```python
from tests.fake_bridge import FakeBomb


def test_default_spec_is_single_wires():
    assert [m["type"] for m in FakeBomb().observe()["modules"]] == ["wires"]


def test_multi_module_spec_assigns_sequential_ids():
    mods = FakeBomb("1*Wires 1*Button 1*Keypad").observe()["modules"]
    assert [(m["id"], m["type"]) for m in mods] == [
        (1, "wires"), (2, "button"), (3, "keypad")]


def test_wires_correct_cut_solves_only_that_module():
    bomb = FakeBomb("1*Wires 1*Button")
    assert bomb.act(1, "cut 3")["result"] == "success"
    assert bomb.observe()["state"] == "active"


def test_bomb_defuses_when_all_modules_solved():
    bomb = FakeBomb("1*Wires 1*Button")
    bomb.act(1, "cut 3")
    assert bomb.act(2, "tap")["bomb"] == "defused"


def test_button_observation_shows_color_and_label_only():
    assert FakeBomb("1*Button").observe(module_id=1) == {
        "id": 1, "type": "button", "solved": False, "color": "red", "label": "HOLD"}


def test_keypad_observation_shows_symbols_only():
    assert FakeBomb("1*Keypad").observe(module_id=1) == {
        "id": 1, "type": "keypad", "solved": False,
        "symbols": ["copyright", "filledstar", "hollowstar", "smileyface"]}


def test_wrong_keypad_press_strikes():
    assert FakeBomb("1*Keypad").act(1, "press 4 3 2 1")["result"] == "strike"


def test_three_strikes_explode():
    bomb = FakeBomb("1*Wires 1*Keypad")
    bomb.act(1, "cut 1"); bomb.act(1, "cut 2")
    assert bomb.act(1, "cut 4")["bomb"] == "exploded"
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_fake_bridge.py -v`
Expected: FAIL — `TypeError`/`AssertionError`

- [ ] **Step 3: Rewrite `tests/fake_bridge.py`**

```python
"""Scripted in-process bridge: the real wire protocol, no game, no Unity.

The harness's fast test double (NOT a substitute for testing the real bridge,
which the NUnit core tests + the live suite cover). The leakage rule applies:
solution state (correct cut / press order) lives only inside each module's
act(); observe() never exposes it.
"""
from __future__ import annotations

import json
import socket
import threading
from typing import Any


class _Module:
    type = "module"

    def __init__(self, module_id: int):
        self.id = module_id
        self.solved = False

    def observe(self) -> dict[str, Any]:
        raise NotImplementedError

    def act(self, command: str) -> str:
        """Return 'success' | 'strike' | 'rejected:<reason>'; set self.solved on success."""
        raise NotImplementedError


class _Wires(_Module):
    type = "wires"

    def __init__(self, module_id: int):
        super().__init__(module_id)
        self.wires = ["red", "blue", "yellow", "blue"]
        self._correct = "3"

    def observe(self) -> dict[str, Any]:
        return {"id": self.id, "type": "wires", "solved": self.solved, "wires": list(self.wires)}

    def act(self, command: str) -> str:
        parts = command.split()
        if len(parts) != 2 or parts[0] != "cut" or parts[1] not in {"1", "2", "3", "4"}:
            return "rejected:expected 'cut <1-4>'"
        if parts[1] == self._correct:
            self.solved = True
            return "success"
        return "strike"


class _Button(_Module):
    type = "button"

    def __init__(self, module_id: int):
        super().__init__(module_id)
        self.color = "red"
        self.label = "HOLD"
        self._correct = "tap"

    def observe(self) -> dict[str, Any]:
        return {"id": self.id, "type": "button", "solved": self.solved,
                "color": self.color, "label": self.label}

    def act(self, command: str) -> str:
        if command not in {"tap", "hold", "release on 4"}:
            return "rejected:expected 'tap', 'hold', or 'release on <digit>'"
        if command == self._correct:
            self.solved = True
            return "success"
        return "strike"


class _Keypad(_Module):
    type = "keypad"

    def __init__(self, module_id: int):
        super().__init__(module_id)
        self.symbols = ["copyright", "filledstar", "hollowstar", "smileyface"]
        self._correct = "press 2 4 1 3"

    def observe(self) -> dict[str, Any]:
        return {"id": self.id, "type": "keypad", "solved": self.solved, "symbols": list(self.symbols)}

    def act(self, command: str) -> str:
        if not command.startswith("press ") or sorted(command.split()[1:]) != list("1234"):
            return "rejected:expected 'press <four of 1-4>'"
        if command == self._correct:
            self.solved = True
            return "success"
        return "strike"


_MODULE_TYPES = {"Wires": _Wires, "Button": _Button, "Keypad": _Keypad}


def _parse_spec(spec: str) -> list[type[_Module]]:
    """'1*Wires 1*Button' -> [_Wires, _Button]. Bare 'Wires' counts as 1; flags ignored."""
    out: list[type[_Module]] = []
    for token in spec.split():
        if "time:" in token or ":" in token:
            continue
        count, _, name = token.partition("*")
        if not name:
            count, name = "1", count
        cls = _MODULE_TYPES.get(name)
        if cls:
            out.extend([cls] * int(count))
    return out or [_Wires]


class FakeBomb:
    """Modules built from a mission spec. Three strikes explode; all-solved defuses."""

    def __init__(self, spec: str = "1*Wires"):
        self.modules: dict[int, _Module] = {
            i: cls(i) for i, cls in enumerate(_parse_spec(spec), start=1)}
        self.strikes = 0
        self.timer = 300
        self.timer_running = False
        self.state = "active"

    def start_mission(self, spec: str) -> dict[str, Any]:
        self.__init__(spec)
        return {"modules": self._module_list()}

    def _module_list(self) -> list[dict[str, Any]]:
        return [{"id": m.id, "type": m.type, "face": "front",
                 "position": [m.id - 1, 0], "solved": m.solved} for m in self.modules.values()]

    def observe(self, module_id: int | None = None) -> dict[str, Any]:
        if module_id is None:
            return {"timer": self.timer, "strikes": self.strikes, "state": self.state,
                    "serial": "AB3CD1", "batteries": 2,
                    "indicators": [{"label": "FRK", "lit": True}], "ports": ["parallel"],
                    "modules": self._module_list()}
        if module_id not in self.modules:
            raise KeyError(f"no module {module_id}")
        return self.modules[module_id].observe()

    def act(self, module_id: int, command: str) -> dict[str, Any]:
        def result(kind: str, reason: str | None = None) -> dict[str, Any]:
            out: dict[str, Any] = {"result": kind, "strikes": self.strikes, "bomb": self.state}
            if reason:
                out["reason"] = reason
            return out

        if module_id not in self.modules:
            return result("rejected", f"no module {module_id}")
        module = self.modules[module_id]
        if module.solved or self.state != "active":
            return result("rejected", "module not active")
        outcome = module.act(command)
        if outcome.startswith("rejected:"):
            return result("rejected", outcome.split(":", 1)[1])
        if outcome == "success":
            if all(m.solved for m in self.modules.values()):
                self.state = "defused"
            return result("success")
        self.strikes += 1
        if self.strikes >= 3:
            self.state = "exploded"
        return result("strike")


class FakeBridgeServer:
    """Serves one FakeBomb on an ephemeral localhost port; handles one connection."""

    def __init__(self, spec: str = "1*Wires"):
        self.bomb = FakeBomb(spec)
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
            elif req["type"] == "start_mission":
                data = self.bomb.start_mission(req["spec"])
            elif req["type"] == "timer":
                self.bomb.timer_running = req["running"]
                data = {"running": self.bomb.timer_running}
            elif req["type"] == "status":
                data = {"state": self.bomb.state, "strikes": self.bomb.strikes}
            else:
                return events, {"id": req["id"], "ok": False, "error": f"unknown type: {req['type']}"}
            return events, {"id": req["id"], "ok": True, "data": data}
        except KeyError as e:
            return events, {"id": req["id"], "ok": False, "error": str(e)}

    def close(self) -> None:
        self._sock.close()
```

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest tests/test_fake_bridge.py -v`
Expected: 8 passed

- [ ] **Step 5: Full suite — no regressions**

Run: `uv run pytest`
Expected: all green.

- [ ] **Step 6: Commit**

```bash
git add tests/fake_bridge.py tests/test_fake_bridge.py
git commit -m "feat: multi-module fake bridge from mission spec"
```

---

### Task A3: Button & Keypad leakage fixtures

Lock the allowlist for the new module types: observations contain exactly the human-visible fields, and no solution attribute leaks.

**Files:** Test `tests/test_leakage.py` (create).

- [ ] **Step 1: Tests** (`tests/test_leakage.py`)

```python
"""Allowlist leakage guards: observations expose only human-visible fields.

Allowlist (not blocklist): a new serializer field fails by default, forcing a
deliberate decision about whether a human could see it. These MUST match the
C# core's SerializerTests allowlists.
"""
from tests.fake_bridge import FakeBomb

WIRES_ALLOWED = {"id", "type", "solved", "wires"}
BUTTON_ALLOWED = {"id", "type", "solved", "color", "label"}
KEYPAD_ALLOWED = {"id", "type", "solved", "symbols"}
BOMB_ALLOWED = {"timer", "strikes", "state", "serial", "batteries", "indicators", "ports", "modules"}


def test_wires_observation_is_exactly_allowlisted():
    assert set(FakeBomb("1*Wires").observe(1)) == WIRES_ALLOWED


def test_button_observation_is_exactly_allowlisted():
    assert set(FakeBomb("1*Button").observe(1)) == BUTTON_ALLOWED


def test_keypad_observation_is_exactly_allowlisted():
    assert set(FakeBomb("1*Keypad").observe(1)) == KEYPAD_ALLOWED


def test_bomb_observation_is_exactly_allowlisted():
    assert set(FakeBomb("1*Wires").observe()) == BOMB_ALLOWED


def test_no_solution_attribute_leaks():
    bomb = FakeBomb("1*Wires 1*Button 1*Keypad")
    for module_id in (1, 2, 3):
        obs = bomb.observe(module_id)
        assert not any("correct" in k or "answer" in k for k in obs)
```

- [ ] **Step 2: Run**

Run: `uv run pytest tests/test_leakage.py -v`
Expected: 5 passed.

- [ ] **Step 3: Commit**

```bash
git add tests/test_leakage.py
git commit -m "test: Button/Keypad/bomb leakage allowlist fixtures"
```

---

### Task A4: Scripted-player

A scripted, no-LLM agent that plays a known solution through a `GameClient`, mirroring the orchestrator's timer discipline. Unit-tested here against a known-solution fake bomb; reused by the live suite (Task D1) against the real bridge, where the solution comes from `ktane.log`.

**Files:** Create `tests/scripted_player.py`, `tests/test_scripted_player.py`.

**Interfaces:**
- Consumes: `GameClient` (`observe`, `act`, `set_timer`, `start_mission`, `pop_events`), `FakeBridgeServer(spec)`.
- Produces: `play_solution(client, solution: dict[int, list[str]]) -> str` returning terminal bomb state (`"defused"`|`"exploded"`).

- [ ] **Step 1: Failing tests** (`tests/test_scripted_player.py`)

```python
import pytest

from bombench.game_client import GameClient
from tests.fake_bridge import FakeBridgeServer
from tests.scripted_player import play_solution


@pytest.fixture
def connect():
    servers = []

    def _connect(spec):
        server = FakeBridgeServer(spec)
        servers.append(server)
        return GameClient("127.0.0.1", server.port)

    yield _connect
    for s in servers:
        s.close()


def test_player_defuses_single_wires(connect):
    assert play_solution(connect("1*Wires"), {1: ["cut 3"]}) == "defused"


def test_player_defuses_multi_module_bomb(connect):
    client = connect("1*Wires 1*Button 1*Keypad")
    assert play_solution(client, {1: ["cut 3"], 2: ["tap"], 3: ["press 2 4 1 3"]}) == "defused"


def test_player_surfaces_explosion(connect):
    assert play_solution(connect("1*Wires"), {1: ["cut 1", "cut 2", "cut 4"]}) == "exploded"
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_scripted_player.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'tests.scripted_player'`

- [ ] **Step 3: Write `tests/scripted_player.py`**

```python
"""Scripted no-LLM agent: plays a known solution through the bridge protocol.

Removing the model means any failure is a code bug, not model ability — this is
why bridge correctness is gated on the scripted-player, not on an LLM. Run before
any benchmark batch.
"""
from __future__ import annotations

from bombench.game_client import GameClient


def play_solution(client: GameClient, solution: dict[int, list[str]]) -> str:
    """Execute each module's commands in order, mirroring the orchestrator's timer
    discipline (timer runs only during act). Returns the terminal bomb state once
    defused/exploded, else the last-seen state.
    """
    client.observe()
    state = "active"
    for module_id, commands in solution.items():
        client.observe(module_id)
        for command in commands:
            client.set_timer(True)
            result = client.act(module_id, command)
            client.set_timer(False)
            state = result["bomb"]
            if state in ("defused", "exploded"):
                return state
    return state
```

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest tests/test_scripted_player.py -v`
Expected: 3 passed

- [ ] **Step 5: Full suite**

Run: `uv run pytest`
Expected: all green.

- [ ] **Step 6: Commit**

```bash
git add tests/scripted_player.py tests/test_scripted_player.py
git commit -m "feat: scripted-player (no-LLM known-solution player)"
```

---

## PART B — Bridge core (C#, POCO, NUnit TDD)

> Files under `Bridge/Core/` must not reference `UnityEngine` or `Assembly-CSharp`. Run C# tests with `dotnet test BridgeCore.Tests` from `./KtaneTwitchPlays`. Commit in the **fork** repo (`cd KtaneTwitchPlays`).

### Task B1: Core project scaffold — `IBombView`, DTOs, FakeBombView, NUnit project

**Files (fork):** Create `Bridge/Core/IBombView.cs`, `BridgeCore.Tests/BridgeCore.Tests.csproj`, `BridgeCore.Tests/FakeBombView.cs`, `BridgeCore.Tests/SmokeTest.cs`.

**Interfaces:**
- Produces: `IBombView`, `BombInfo`, `ModuleView`, `Indicator`, `ActSnapshot`; `FakeBombView` test double; a runnable `dotnet test`.

- [ ] **Step 1: Write `Bridge/Core/IBombView.cs`**

```csharp
using System.Collections;
using System.Collections.Generic;

namespace Bombench.Bridge.Core
{
    // The seam between the POCO core and the live game. The Unity adapter implements
    // this; tests implement it in-memory. No UnityEngine types appear here.
    public interface IBombView
    {
        BombInfo ReadBomb();
        ModuleView ReadModule(int id);            // null if no such module
        bool HasModule(int id);
        ActSnapshot Snapshot(int id);             // strikes + solved BEFORE a command
        IEnumerator ExecuteCommand(int id, string command);  // runs to completion
        string LastRejectionText { get; }         // solver feedback captured during ExecuteCommand
        int Strikes { get; }
        string Phase { get; }                     // "active" | "defused" | "exploded"
        void SetTimerRunning(bool running);
        IEnumerator StartMission(string spec);    // launch + wait for spawn
    }

    public struct ActSnapshot { public int Strikes; public bool Solved; }

    public class Indicator { public string Label; public bool Lit; }

    public class ModuleView
    {
        public int Id;
        public string Type;          // "wires" | "button" | "keypad"
        public bool Solved;
        public string Face;          // "front" | "back"
        public int Col, Row;
        // Type-specific visible state (only the matching one is populated):
        public string[] Wires;       // wires
        public string Color, Label;  // button
        public string[] Symbols;     // keypad
    }

    public class BombInfo
    {
        public double Timer;
        public int Strikes;
        public string Phase;
        public string Serial;
        public int Batteries;
        public Indicator[] Indicators;
        public string[] Ports;
        public ModuleView[] Modules; // common fields only; visible state omitted at bomb level
    }
}
```

- [ ] **Step 2: Write the NUnit project** (`BridgeCore.Tests/BridgeCore.Tests.csproj`)

```xml
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
    <Nullable>disable</Nullable>
    <IsPackable>false</IsPackable>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Newtonsoft.Json" Version="13.0.3" />
    <PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.11.1" />
    <PackageReference Include="NUnit" Version="4.2.2" />
    <PackageReference Include="NUnit3TestAdapter" Version="4.6.0" />
  </ItemGroup>
  <ItemGroup>
    <!-- Compile the POCO core into the test project (single source of truth). -->
    <Compile Include="..\TwitchPlaysAssembly\Src\Bridge\Core\*.cs" />
  </ItemGroup>
</Project>
```

- [ ] **Step 3: Write `BridgeCore.Tests/FakeBombView.cs`** (in-memory double mirroring the Python `FakeBomb` semantics)

```csharp
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using Bombench.Bridge.Core;

namespace BridgeCore.Tests
{
    public class FakeModule
    {
        public int Id; public string Type; public bool Solved;
        public string[] Wires; public string Color, Label; public string[] Symbols;
        public System.Func<string, string> Act; // returns "success"|"strike"|"rejected:reason"
    }

    public class FakeBombView : IBombView
    {
        private readonly Dictionary<int, FakeModule> _modules = new Dictionary<int, FakeModule>();
        public int Strikes { get; private set; }
        public bool TimerRunning { get; private set; }
        public string LastRejectionText { get; private set; }

        public FakeBombView(params FakeModule[] modules)
        {
            foreach (var m in modules) _modules[m.Id] = m;
        }

        public static FakeBombView SingleWires() => new FakeBombView(new FakeModule {
            Id = 1, Type = "wires", Wires = new[] { "red", "blue", "yellow", "blue" },
            Act = cmd => cmd == "cut 3" ? "success"
                       : (cmd.StartsWith("cut ") ? "strike" : "rejected:expected 'cut <1-4>'") });

        public bool HasModule(int id) => _modules.ContainsKey(id);
        public ActSnapshot Snapshot(int id) =>
            new ActSnapshot { Strikes = Strikes, Solved = _modules[id].Solved };

        public IEnumerator ExecuteCommand(int id, string command)
        {
            LastRejectionText = null;
            var outcome = _modules[id].Act(command);
            if (outcome == "success") _modules[id].Solved = true;
            else if (outcome == "strike") Strikes++;
            else LastRejectionText = outcome.Substring("rejected:".Length);
            yield break;
        }

        public int StrikesAfter(int id) => Strikes; // helper for tests
        public string Phase =>
            Strikes >= 3 ? "exploded" : _modules.Values.All(m => m.Solved) ? "defused" : "active";

        public void SetTimerRunning(bool running) => TimerRunning = running;
        public IEnumerator StartMission(string spec) { yield break; }

        public ModuleView ReadModule(int id)
        {
            if (!_modules.TryGetValue(id, out var m)) return null;
            return new ModuleView {
                Id = m.Id, Type = m.Type, Solved = m.Solved, Face = "front", Col = m.Id - 1, Row = 0,
                Wires = m.Wires, Color = m.Color, Label = m.Label, Symbols = m.Symbols };
        }

        public BombInfo ReadBomb() => new BombInfo {
            Timer = 300, Strikes = Strikes, Phase = Phase, Serial = "AB3CD1", Batteries = 2,
            Indicators = new[] { new Indicator { Label = "FRK", Lit = true } },
            Ports = new[] { "parallel" },
            Modules = _modules.Values.Select(m => new ModuleView {
                Id = m.Id, Type = m.Type, Solved = m.Solved, Face = "front", Col = m.Id - 1, Row = 0
            }).ToArray() };
    }
}
```

- [ ] **Step 4: Smoke test** (`BridgeCore.Tests/SmokeTest.cs`)

```csharp
using Bombench.Bridge.Core;
using BridgeCore.Tests;
using NUnit.Framework;

public class SmokeTest
{
    [Test]
    public void FakeBombView_starts_active_with_one_module()
    {
        var view = FakeBombView.SingleWires();
        Assert.That(view.Phase, Is.EqualTo("active"));
        Assert.That(view.ReadBomb().Modules.Length, Is.EqualTo(1));
    }
}
```

- [ ] **Step 5: Run**

Run (from `./KtaneTwitchPlays`): `dotnet test BridgeCore.Tests`
Expected: 1 passed.

- [ ] **Step 6: Commit (in the fork)**

```bash
cd KtaneTwitchPlays
git add TwitchPlaysAssembly/Src/Bridge/Core/IBombView.cs BridgeCore.Tests
git commit -m "feat: bridge core seam (IBombView, DTOs) + NUnit project"
```

---

### Task B2: Protocol — parse requests, frame responses & events

**Files (fork):** Create `Bridge/Core/Protocol.cs`; Test `BridgeCore.Tests/ProtocolTests.cs`.

**Interfaces:**
- Produces: `Protocol.ParseRequest(string line) -> (long id, string type, JObject req)`; `Protocol.Response(long id, JToken data) -> string`; `Protocol.Error(long id, string error) -> string`; `Protocol.Event(string name, JToken data) -> string`. All framed lines are single-line JSON (no embedded newlines).

- [ ] **Step 1: Failing tests** (`BridgeCore.Tests/ProtocolTests.cs`)

```csharp
using Bombench.Bridge.Core;
using Newtonsoft.Json.Linq;
using NUnit.Framework;

public class ProtocolTests
{
    [Test]
    public void ParseRequest_extracts_id_type_and_params()
    {
        var (id, type, req) = Protocol.ParseRequest("{\"id\":7,\"type\":\"act\",\"module_id\":2,\"command\":\"cut 3\"}");
        Assert.That(id, Is.EqualTo(7));
        Assert.That(type, Is.EqualTo("act"));
        Assert.That(req.Value<int>("module_id"), Is.EqualTo(2));
    }

    [Test]
    public void Response_frames_ok_with_data_single_line()
    {
        var line = Protocol.Response(7, new JObject { ["result"] = "success" });
        Assert.That(line, Does.Not.Contain("\n"));
        var o = JObject.Parse(line);
        Assert.That(o.Value<long>("id"), Is.EqualTo(7));
        Assert.That(o.Value<bool>("ok"), Is.True);
        Assert.That(o["data"].Value<string>("result"), Is.EqualTo("success"));
    }

    [Test]
    public void Error_frames_ok_false_with_message()
    {
        var o = JObject.Parse(Protocol.Error(8, "no module 9"));
        Assert.That(o.Value<bool>("ok"), Is.False);
        Assert.That(o.Value<string>("error"), Is.EqualTo("no module 9"));
    }

    [Test]
    public void Event_frames_name_and_data()
    {
        var o = JObject.Parse(Protocol.Event("strike", new JObject { ["strikes"] = 1 }));
        Assert.That(o.Value<string>("event"), Is.EqualTo("strike"));
        Assert.That(o.Value<int>("strikes"), Is.EqualTo(1));
    }
}
```

- [ ] **Step 2: Run to verify they fail**

Run: `dotnet test BridgeCore.Tests --filter ProtocolTests`
Expected: FAIL — `Protocol` does not exist (compile error).

- [ ] **Step 3: Write `Bridge/Core/Protocol.cs`**

```csharp
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace Bombench.Bridge.Core
{
    public static class Protocol
    {
        public static (long id, string type, JObject req) ParseRequest(string line)
        {
            var req = JObject.Parse(line);
            return (req.Value<long>("id"), req.Value<string>("type"), req);
        }

        public static string Response(long id, JToken data)
            => new JObject { ["id"] = id, ["ok"] = true, ["data"] = data ?? new JObject() }
                .ToString(Formatting.None);

        public static string Error(long id, string error)
            => new JObject { ["id"] = id, ["ok"] = false, ["error"] = error }
                .ToString(Formatting.None);

        public static string Event(string name, JToken data)
        {
            var payload = data as JObject ?? new JObject();
            payload["event"] = name;
            return payload.ToString(Formatting.None);
        }
    }
}
```

- [ ] **Step 4: Run to verify they pass**

Run: `dotnet test BridgeCore.Tests --filter ProtocolTests`
Expected: 4 passed.

- [ ] **Step 5: Commit (fork)**

```bash
git add TwitchPlaysAssembly/Src/Bridge/Core/Protocol.cs BridgeCore.Tests/ProtocolTests.cs
git commit -m "feat: bridge protocol framing"
```

---

### Task B3: ActResult — pure delta → result

**Files (fork):** Create `Bridge/Core/ActResult.cs`; Test `BridgeCore.Tests/ActResultTests.cs`.

**Interfaces:**
- Produces: `ActResult.Compute(ActSnapshot before, int strikesAfter, bool solvedAfter, string phase, string rejectionText) -> JObject`.

- [ ] **Step 1: Failing tests** (truth table) (`BridgeCore.Tests/ActResultTests.cs`)

```csharp
using Bombench.Bridge.Core;
using NUnit.Framework;

public class ActResultTests
{
    [Test]
    public void Solve_delta_is_success()
    {
        var r = ActResult.Compute(new ActSnapshot { Strikes = 0, Solved = false }, 0, true, "defused", null);
        Assert.That(r.Value<string>("result"), Is.EqualTo("success"));
        Assert.That(r.Value<string>("bomb"), Is.EqualTo("defused"));
        Assert.That(r["reason"], Is.Null);
    }

    [Test]
    public void Strike_delta_is_strike()
    {
        var r = ActResult.Compute(new ActSnapshot { Strikes = 0, Solved = false }, 1, false, "active", null);
        Assert.That(r.Value<string>("result"), Is.EqualTo("strike"));
        Assert.That(r.Value<int>("strikes"), Is.EqualTo(1));
    }

    [Test]
    public void No_delta_is_rejected_with_reason()
    {
        var r = ActResult.Compute(new ActSnapshot { Strikes = 0, Solved = false }, 0, false, "active", "expected 'cut <1-4>'");
        Assert.That(r.Value<string>("result"), Is.EqualTo("rejected"));
        Assert.That(r.Value<string>("reason"), Is.EqualTo("expected 'cut <1-4>'"));
    }

    [Test]
    public void Rejected_without_text_gets_default_reason()
    {
        var r = ActResult.Compute(new ActSnapshot { Strikes = 0, Solved = false }, 0, false, "active", null);
        Assert.That(r.Value<string>("reason"), Is.EqualTo("command rejected"));
    }
}
```

- [ ] **Step 2: Run to verify they fail**

Run: `dotnet test BridgeCore.Tests --filter ActResultTests`
Expected: FAIL — `ActResult` does not exist.

- [ ] **Step 3: Write `Bridge/Core/ActResult.cs`**

```csharp
using Newtonsoft.Json.Linq;

namespace Bombench.Bridge.Core
{
    public static class ActResult
    {
        public static JObject Compute(ActSnapshot before, int strikesAfter, bool solvedAfter,
                                      string phase, string rejectionText)
        {
            string result = solvedAfter && !before.Solved ? "success"
                          : strikesAfter > before.Strikes ? "strike"
                          : "rejected";
            var data = new JObject { ["result"] = result, ["strikes"] = strikesAfter, ["bomb"] = phase };
            if (result == "rejected")
                data["reason"] = string.IsNullOrEmpty(rejectionText) ? "command rejected" : rejectionText;
            return data;
        }
    }
}
```

- [ ] **Step 4: Run to verify they pass**

Run: `dotnet test BridgeCore.Tests --filter ActResultTests`
Expected: 4 passed.

- [ ] **Step 5: Commit (fork)**

```bash
git add TwitchPlaysAssembly/Src/Bridge/Core/ActResult.cs BridgeCore.Tests/ActResultTests.cs
git commit -m "feat: pure act-result-from-deltas"
```

---

### Task B4: Serializers — DTO → allowlisted JSON

**Files (fork):** Create `Bridge/Core/Serializers.cs`; Test `BridgeCore.Tests/SerializerTests.cs`.

**Interfaces:**
- Produces: `Serializers.Bomb(BombInfo) -> JObject`; `Serializers.Module(ModuleView) -> JObject` (dispatches by `Type`). Allowlists MUST equal the Python fixtures in `tests/test_leakage.py`.

- [ ] **Step 1: Failing tests** (`BridgeCore.Tests/SerializerTests.cs`)

```csharp
using System.Linq;
using Bombench.Bridge.Core;
using NUnit.Framework;

public class SerializerTests
{
    [Test]
    public void Wires_module_is_exactly_allowlisted()
    {
        var json = Serializers.Module(new ModuleView {
            Id = 1, Type = "wires", Solved = false, Wires = new[] { "red", "blue", "yellow", "blue" } });
        CollectionAssert.AreEquivalent(new[] { "id", "type", "solved", "wires" },
            json.Properties().Select(p => p.Name));
        Assert.That(json["wires"].ToObject<string[]>(), Is.EqualTo(new[] { "red", "blue", "yellow", "blue" }));
    }

    [Test]
    public void Button_module_is_exactly_allowlisted()
    {
        var json = Serializers.Module(new ModuleView { Id = 2, Type = "button", Color = "red", Label = "HOLD" });
        CollectionAssert.AreEquivalent(new[] { "id", "type", "solved", "color", "label" },
            json.Properties().Select(p => p.Name));
    }

    [Test]
    public void Keypad_module_is_exactly_allowlisted()
    {
        var json = Serializers.Module(new ModuleView {
            Id = 3, Type = "keypad", Symbols = new[] { "copyright", "filledstar" } });
        CollectionAssert.AreEquivalent(new[] { "id", "type", "solved", "symbols" },
            json.Properties().Select(p => p.Name));
    }

    [Test]
    public void Bomb_is_exactly_allowlisted_and_module_list_has_no_visible_state()
    {
        var json = Serializers.Bomb(new BombInfo {
            Timer = 300, Strikes = 0, Phase = "active", Serial = "AB3CD1", Batteries = 2,
            Indicators = new[] { new Indicator { Label = "FRK", Lit = true } },
            Ports = new[] { "parallel" },
            Modules = new[] { new ModuleView { Id = 1, Type = "wires", Face = "front", Col = 0, Row = 0,
                                               Wires = new[] { "red" } } } });
        CollectionAssert.AreEquivalent(
            new[] { "timer", "strikes", "state", "serial", "batteries", "indicators", "ports", "modules" },
            json.Properties().Select(p => p.Name));
        // module list carries identity only, never visible state
        CollectionAssert.AreEquivalent(new[] { "id", "type", "face", "position", "solved" },
            ((Newtonsoft.Json.Linq.JObject)json["modules"][0]).Properties().Select(p => p.Name));
        Assert.That(json.Value<string>("state"), Is.EqualTo("active"));
    }
}
```

- [ ] **Step 2: Run to verify they fail**

Run: `dotnet test BridgeCore.Tests --filter SerializerTests`
Expected: FAIL — `Serializers` does not exist.

- [ ] **Step 3: Write `Bridge/Core/Serializers.cs`**

```csharp
using System.Linq;
using Newtonsoft.Json.Linq;

namespace Bombench.Bridge.Core
{
    public static class Serializers
    {
        // Bomb-level module entries carry identity only — never per-type visible state.
        private static JObject ModuleIdentity(ModuleView m) => new JObject {
            ["id"] = m.Id, ["type"] = m.Type, ["face"] = m.Face,
            ["position"] = new JArray(m.Col, m.Row), ["solved"] = m.Solved };

        public static JObject Bomb(BombInfo b)
        {
            var indicators = new JArray(b.Indicators.Select(i =>
                new JObject { ["label"] = i.Label, ["lit"] = i.Lit }));
            return new JObject {
                ["timer"] = b.Timer, ["strikes"] = b.Strikes, ["state"] = b.Phase,
                ["serial"] = b.Serial, ["batteries"] = b.Batteries,
                ["indicators"] = indicators, ["ports"] = new JArray(b.Ports),
                ["modules"] = new JArray(b.Modules.Select(ModuleIdentity)) };
        }

        public static JObject Module(ModuleView m)
        {
            var json = new JObject { ["id"] = m.Id, ["type"] = m.Type, ["solved"] = m.Solved };
            switch (m.Type)
            {
                case "wires":  json["wires"] = new JArray(m.Wires); break;
                case "button": json["color"] = m.Color; json["label"] = m.Label; break;
                case "keypad": json["symbols"] = new JArray(m.Symbols); break;
            }
            return json;
        }
    }
}
```

- [ ] **Step 4: Run to verify they pass**

Run: `dotnet test BridgeCore.Tests --filter SerializerTests`
Expected: 4 passed.

- [ ] **Step 5: Commit (fork)**

```bash
git add TwitchPlaysAssembly/Src/Bridge/Core/Serializers.cs BridgeCore.Tests/SerializerTests.cs
git commit -m "feat: allowlisted observation serializers"
```

---

### Task B5: Dispatcher — route by type; events before response; act coroutine

**Files (fork):** Create `Bridge/Core/Dispatcher.cs`; Test `BridgeCore.Tests/DispatcherTests.cs`.

**Interfaces:**
- Consumes: `IBombView`, `Protocol`, `ActResult`, `Serializers`.
- Produces: `Dispatcher.Dispatch(string line, IBombView view, Action<string> send) -> IEnumerator`. Synchronous requests write one response line; `act`/`start_mission` are coroutines (driven to completion). Events are sent before the response. Tests pump the enumerator with a helper.

- [ ] **Step 1: Failing tests** (`BridgeCore.Tests/DispatcherTests.cs`)

```csharp
using System.Collections;
using System.Collections.Generic;
using Bombench.Bridge.Core;
using BridgeCore.Tests;
using Newtonsoft.Json.Linq;
using NUnit.Framework;

public class DispatcherTests
{
    private static List<string> Run(string line, IBombView view)
    {
        var sent = new List<string>();
        var e = Dispatcher.Dispatch(line, view, sent.Add);
        while (e.MoveNext()) { }   // pump the coroutine to completion
        return sent;
    }

    [Test]
    public void Observe_bomb_returns_edgework_and_modules()
    {
        var sent = Run("{\"id\":1,\"type\":\"observe\"}", FakeBombView.SingleWires());
        var data = JObject.Parse(sent[0])["data"];
        Assert.That(data.Value<string>("serial"), Is.EqualTo("AB3CD1"));
        Assert.That(data["modules"][0].Value<string>("type"), Is.EqualTo("wires"));
    }

    [Test]
    public void Observe_module_returns_visible_state()
    {
        var sent = Run("{\"id\":2,\"type\":\"observe\",\"module_id\":1}", FakeBombView.SingleWires());
        Assert.That(JObject.Parse(sent[0])["data"]["wires"].ToObject<string[]>(),
            Is.EqualTo(new[] { "red", "blue", "yellow", "blue" }));
    }

    [Test]
    public void Successful_act_pushes_events_before_response()
    {
        var sent = Run("{\"id\":3,\"type\":\"act\",\"module_id\":1,\"command\":\"cut 3\"}",
                       FakeBombView.SingleWires());
        // events first, response last
        Assert.That(JObject.Parse(sent[0]).Value<string>("event"), Is.EqualTo("module_solved"));
        Assert.That(JObject.Parse(sent[1]).Value<string>("event"), Is.EqualTo("bomb_defused"));
        var resp = JObject.Parse(sent[2]);
        Assert.That(resp.Value<bool>("ok"), Is.True);
        Assert.That(resp["data"].Value<string>("result"), Is.EqualTo("success"));
    }

    [Test]
    public void Strike_act_pushes_strike_event()
    {
        var sent = Run("{\"id\":4,\"type\":\"act\",\"module_id\":1,\"command\":\"cut 1\"}",
                       FakeBombView.SingleWires());
        Assert.That(JObject.Parse(sent[0]).Value<string>("event"), Is.EqualTo("strike"));
        Assert.That(JObject.Parse(sent[1])["data"].Value<string>("result"), Is.EqualTo("strike"));
    }

    [Test]
    public void Rejected_act_has_reason_no_event()
    {
        var sent = Run("{\"id\":5,\"type\":\"act\",\"module_id\":1,\"command\":\"wiggle\"}",
                       FakeBombView.SingleWires());
        Assert.That(sent.Count, Is.EqualTo(1)); // no event line
        Assert.That(JObject.Parse(sent[0])["data"].Value<string>("result"), Is.EqualTo("rejected"));
    }

    [Test]
    public void Timer_and_status_round_trip()
    {
        var view = FakeBombView.SingleWires();
        Assert.That(JObject.Parse(Run("{\"id\":6,\"type\":\"timer\",\"running\":false}", view)[0])
            ["data"].Value<bool>("running"), Is.False);
        Assert.That(JObject.Parse(Run("{\"id\":7,\"type\":\"status\"}", view)[0])
            ["data"].Value<string>("state"), Is.EqualTo("active"));
    }

    [Test]
    public void Unknown_type_errors()
    {
        var o = JObject.Parse(Run("{\"id\":8,\"type\":\"dance\"}", FakeBombView.SingleWires())[0]);
        Assert.That(o.Value<bool>("ok"), Is.False);
    }
}
```

- [ ] **Step 2: Run to verify they fail**

Run: `dotnet test BridgeCore.Tests --filter DispatcherTests`
Expected: FAIL — `Dispatcher` does not exist.

- [ ] **Step 3: Write `Bridge/Core/Dispatcher.cs`**

```csharp
using System;
using System.Collections;
using Newtonsoft.Json.Linq;

namespace Bombench.Bridge.Core
{
    public static class Dispatcher
    {
        public static IEnumerator Dispatch(string line, IBombView view, Action<string> send)
        {
            long id; string type; JObject req;
            try { (id, type, req) = Protocol.ParseRequest(line); }
            catch (Exception e) { send(Protocol.Error(0, "bad request: " + e.Message)); yield break; }

            switch (type)
            {
                case "observe":
                    var moduleTok = req["module_id"];
                    if (moduleTok == null || moduleTok.Type == JTokenType.Null)
                        send(Protocol.Response(id, Serializers.Bomb(view.ReadBomb())));
                    else
                    {
                        int mid = (int)moduleTok;
                        if (!view.HasModule(mid)) send(Protocol.Error(id, "no module " + mid));
                        else send(Protocol.Response(id, Serializers.Module(view.ReadModule(mid))));
                    }
                    yield break;

                case "timer":
                    view.SetTimerRunning(req.Value<bool>("running"));
                    send(Protocol.Response(id, new JObject { ["running"] = req.Value<bool>("running") }));
                    yield break;

                case "status":
                    send(Protocol.Response(id, new JObject {
                        ["state"] = view.Phase, ["strikes"] = view.Strikes }));
                    yield break;

                case "act":
                {
                    int mid = req.Value<int>("module_id");
                    if (!view.HasModule(mid)) { send(Protocol.Error(id, "no module " + mid)); yield break; }
                    var before = view.Snapshot(mid);
                    yield return view.ExecuteCommand(mid, req.Value<string>("command"));
                    int strikesAfter = view.Strikes;
                    bool solvedAfter = view.ReadModule(mid).Solved;
                    string phase = view.Phase;
                    var data = ActResult.Compute(before, strikesAfter, solvedAfter, phase, view.LastRejectionText);
                    string result = data.Value<string>("result");
                    if (result == "success") send(Protocol.Event("module_solved", new JObject { ["module_id"] = mid }));
                    if (result == "strike") send(Protocol.Event("strike", new JObject { ["strikes"] = strikesAfter }));
                    if (phase == "defused") send(Protocol.Event("bomb_defused", new JObject()));
                    if (phase == "exploded") send(Protocol.Event("bomb_exploded", new JObject()));
                    send(Protocol.Response(id, data));
                    yield break;
                }

                case "start_mission":
                    yield return view.StartMission(req.Value<string>("spec"));
                    var modules = new JArray();
                    foreach (var m in view.ReadBomb().Modules)
                        modules.Add(new JObject { ["id"] = m.Id, ["type"] = m.Type, ["face"] = m.Face,
                            ["position"] = new JArray(m.Col, m.Row), ["solved"] = m.Solved });
                    send(Protocol.Response(id, new JObject { ["modules"] = modules }));
                    yield break;

                default:
                    send(Protocol.Error(id, "unknown type: " + type));
                    yield break;
            }
        }
    }
}
```

- [ ] **Step 4: Run to verify they pass**

Run: `dotnet test BridgeCore.Tests --filter DispatcherTests`
Expected: 7 passed.

- [ ] **Step 5: Full core suite**

Run: `dotnet test BridgeCore.Tests`
Expected: all green (smoke + Protocol + ActResult + Serializer + Dispatcher).

- [ ] **Step 6: Commit (fork)**

```bash
git add TwitchPlaysAssembly/Src/Bridge/Core/Dispatcher.cs BridgeCore.Tests/DispatcherTests.cs
git commit -m "feat: bridge dispatcher (events-before-response, act coroutine)"
```

---

## PART C — Unity adapter (C#, in-game; review + live-suite gated)

> These tasks touch `UnityEngine`/`Assembly-CSharp` and cannot run under `dotnet test`. Each ends with a **self-review checkpoint**; correctness is gated by the live suite (Part D). API citations are to `./KtaneTwitchPlays`. Two visible-state getters are confirmed at first Unity compile (noted inline) — they name the exact component, not a guess.

### Task C1: Transport swap in `IRCConnection.cs`

Replace the Twitch socket/SSL with a localhost `TcpListener` + newline-JSON reader; keep `OnMessageReceived`/`SendMessage` signatures.

**Files (fork):** Modify `TwitchPlaysAssembly/Src/Helpers/IRCConnection.cs`.

**Interfaces:**
- Produces: `IRCConnection.Instance.TryDequeueRequest(out string line)` (drained by `BridgeServer`); `IRCConnection.Instance.SendToBridge(string line)` (outbound writer).

- [ ] **Step 1: Remove IRC/SSL machinery**

Delete the BouncyCastle TLS stack (`TlsClientProtocol`/`TPTlsClient`/`SecureRandom`, `IRCConnection.cs:572–595`), the insecure fallback (`:600–607`), and PING/PONG (`SendCommand("PING")` `:843`, match `:1053`). Keep the `IRCConnection` MonoBehaviour singleton (`Instance` `:1090`), `OnMessageReceived` (`:1088`), and all `SendMessage` overloads (`:695/698/703`) — only the transport changes.

- [ ] **Step 2: Add the bridge transport fields + reader**

```csharp
// --- bridge transport (replaces IRC socket) ---
private System.Net.Sockets.TcpListener _listener;
private System.Net.Sockets.TcpClient _client;
private System.IO.StreamReader _reader;
private System.IO.StreamWriter _writer;
private readonly object _writeLock = new object();
private readonly System.Collections.Generic.Queue<string> _inbound =
    new System.Collections.Generic.Queue<string>();

private void StartBridge(int port)
{
    _listener = new System.Net.Sockets.TcpListener(System.Net.IPAddress.Loopback, port);
    _listener.Start();
    new System.Threading.Thread(ReadLoop) { IsBackground = true }.Start();
}

private void ReadLoop()
{
    _client = _listener.AcceptTcpClient();
    var stream = _client.GetStream();
    _reader = new System.IO.StreamReader(stream, System.Text.Encoding.UTF8);
    _writer = new System.IO.StreamWriter(stream, new System.Text.UTF8Encoding(false)) { AutoFlush = true };
    string line;
    while ((line = _reader.ReadLine()) != null)
        lock (_inbound) { _inbound.Enqueue(line); }
}

public bool TryDequeueRequest(out string line)
{
    lock (_inbound)
    {
        if (_inbound.Count == 0) { line = null; return false; }
        line = _inbound.Dequeue();
        return true;
    }
}

public void SendToBridge(string line)
{
    lock (_writeLock) { if (_writer != null) _writer.WriteLine(line); }
}
```

- [ ] **Step 3: Repoint startup**

Replace the body of `ConnectToIRC()` (`:549`) — or its call from `Connect()` (`:410`/`:481`) — with `StartBridge(port)`. Read `port` from TP mod settings if available, else default `8765` (matches `config.toml`'s `bridge_port`); record the choice in HANDOFF.md. Leave the `OnMessageReceived` assignment (`TwitchPlaysService.cs:99`) intact — the `act` path still uses it.

- [ ] **Step 4: Self-review checkpoint**

- No remaining BouncyCastle/SSL/PING-PONG references; `using` for BouncyCastle removed.
- `OnMessageReceived`/`SendMessage` signatures unchanged.
- Reader is on a background thread; inbound is queued (no Unity calls off the main thread).
- Commit (fork): `git commit -am "feat: replace IRC transport with localhost TCP/JSON"`.

---

### Task C2: `BridgeServer` MonoBehaviour pump + outbound writer

Drains the inbound queue on the main thread and drives `Dispatcher.Dispatch` as a coroutine; provides the `send` sink over `SendToBridge`.

**Files (fork):** Create `Bridge/Unity/BridgeServer.cs`.

**Interfaces:**
- Consumes: `IRCConnection.Instance.TryDequeueRequest`/`SendToBridge` (C1), `Dispatcher.Dispatch` (B5), `UnityBombView` (C3).
- Produces: a registered MonoBehaviour with a live `IBombView`.

- [ ] **Step 1: Write `Bridge/Unity/BridgeServer.cs`**

```csharp
using Bombench.Bridge.Core;
using UnityEngine;

public class BridgeServer : MonoBehaviour
{
    private IBombView _view;

    public void Bind(IBombView view) { _view = view; }

    private void Update()
    {
        string line;
        while (IRCConnection.Instance.TryDequeueRequest(out line))
            StartCoroutine(Dispatcher.Dispatch(line, _view, IRCConnection.Instance.SendToBridge));
    }
}
```

- [ ] **Step 2: Register the MonoBehaviour**

Attach `BridgeServer` to the GameObject hosting TP's service singletons (alongside `TwitchPlaysService`); call `Bind(new UnityBombView())` (C3) once a bomb is active. `Update`-driven draining keeps all game access on the main thread.

`NOTE (in-game):` because `act`/`start_mission` are single-in-flight by protocol, starting a fresh coroutine per dequeued line is safe; if defensive serialization is wanted, gate `Update` on "no act coroutine running."

- [ ] **Step 3: Self-review checkpoint**

- Inbound drained only in `Update` (main thread).
- The `send` sink is `SendToBridge` (lock-serialized in C1).
- Commit (fork): `git commit -am "feat: BridgeServer main-thread pump"`.

---

### Task C3: `UnityBombView` — live reads + timer

Implements the read side of `IBombView` over `TwitchGame`/`TwitchBomb`/components, and timer control.

**Files (fork):** Create `Bridge/Unity/UnityBombView.cs`.

**Interfaces:**
- Consumes: `TwitchGame.Instance` (`TwitchGame.cs:20/21`), `TwitchBomb` (`TwitchBomb.cs`), vanilla components.
- Produces: `ReadBomb`, `ReadModule`, `HasModule`, `Snapshot`, `Strikes`, `Phase`, `SetTimerRunning`. (`ExecuteCommand`/`StartMission` land in C4/C5 — leave `NotImplementedException` stubs until then.)

- [ ] **Step 1: id assignment + bomb/module reads**

```csharp
using System.Collections.Generic;
using System.Linq;
using Bombench.Bridge.Core;

public partial class UnityBombView : IBombView
{
    private readonly Dictionary<int, TwitchModule> _byId = new Dictionary<int, TwitchModule>();
    private TwitchBomb Bomb => TwitchGame.Instance.Bombs[0];           // TwitchGame.cs:20

    public UnityBombView() { AssignIds(); }

    public void AssignIds()                                            // enumeration order, 1-based
    {
        _byId.Clear();
        int id = 1;
        foreach (var m in TwitchGame.Instance.Modules) _byId[id++] = m; // TwitchGame.cs:21
    }

    public bool HasModule(int id) => _byId.ContainsKey(id);
    public int Strikes => Bomb.StrikeCount;                            // TwitchBomb.cs:775 -> Bomb.NumStrikes

    public string Phase                                               // TwitchGame.cs:170 / TwitchBomb.cs:765
        => Bomb.Bomb.HasDetonated ? "exploded" : Bomb.IsSolved() ? "defused" : "active";

    public ActSnapshot Snapshot(int id)
        => new ActSnapshot { Strikes = Strikes, Solved = _byId[id].Solved }; // TwitchModule.cs:44

    public void SetTimerRunning(bool running)                         // TwitchBomb.cs:723
        => Bomb.Bomb.GetTimer().SetRateModifier(running ? 1f : 0f);   // CONFIRM in-game: 0 freezes

    public ModuleView ReadModule(int id)
    {
        if (!_byId.TryGetValue(id, out var m)) return null;
        var view = new ModuleView { Id = id, Type = TypeOf(m), Solved = m.Solved,
                                    Face = "front", Col = id - 1, Row = 0 };
        FillVisibleState(view, m);   // C-step 2
        return view;
    }

    private static string TypeOf(TwitchModule m)
    {
        var name = m.BombComponent.GetModuleID();   // ComponentSolver.cs:663
        if (name.Contains("Wire")) return "wires";
        if (name.Contains("Button")) return "button";
        if (name.Contains("Keypad")) return "keypad";
        return name;
    }
}
```

`CONFIRM in-game:` `TwitchModule.BombComponent.GetModuleID()` returns a stable vanilla id string for Wires/Button/Keypad; adjust the `TypeOf` mapping to the actual returned values. Face/position are stubbed front/linear for v1 (the harness only needs stable identity); a real face/grid read can come later.

- [ ] **Step 2: visible-state reads (the thin unverified spots — named components)**

```csharp
    private static void FillVisibleState(ModuleView v, TwitchModule m)
    {
        switch (v.Type)
        {
            case "wires":
                var wires = ((WireSetComponent)m.BombComponent).wires;          // WireSetComponentSolver.cs:11
                v.Wires = wires.Select(w => WireColor(w)).ToArray();
                break;
            case "button":
                var button = ((ButtonComponent)m.BombComponent).button;         // ButtonComponentSolver.cs:15
                v.Color = ButtonColor(button);
                v.Label = ButtonLabel(button);
                break;
            case "keypad":
                var buttons = ((KeypadComponent)m.BombComponent).buttons;       // KeypadComponentSolver.cs:11
                v.Symbols = buttons.Select(b => KeypadSymbol(b)).ToArray();
                break;
        }
    }
```

`CONFIRM in-game (read RENDERED state only, never the solver answer):`
- `WireColor(SnippableWire)` — the wire's displayed color enum/name.
- `ButtonColor(PressableButton)` / `ButtonLabel(PressableButton)` — the cap color and the printed word (ABORT/DETONATE/HOLD/PRESS).
- `KeypadSymbol(KeypadButton)` — the rune identity drawn on the key.
Open each component in `./KtaneTwitchPlays` (or the game DLLs) and bind these to the actual public members. These are the only reads not yet pinned; everything around them is fixed.

- [ ] **Step 3: edgework via widget queries**

```csharp
    public BombInfo ReadBomb()
    {
        var b = Bomb;   // TwitchBomb
        return new BombInfo {
            Timer = b.Bomb.GetTimer().TimeRemaining,                    // TwitchBomb.cs:177
            Strikes = Strikes, Phase = Phase,
            Serial = b.QueryWidgets<string>(KMBombInfo.QUERYKEY_GET_SERIAL_NUMBER)
                      .First()["serial"],                               // TwitchBomb.cs:508
            Batteries = b.QueryWidgets<int>(KMBombInfo.QUERYKEY_GET_BATTERIES)
                      .Sum(d => d["numbatteries"]),                     // :455
            Indicators = b.QueryWidgets<string>(KMBombInfo.QUERYKEY_GET_INDICATOR)
                      .Select(d => new Indicator { Label = d["label"], Lit = d["on"] == "True" })
                      .ToArray(),                                       // :461 (on -> lit)
            Ports = b.QueryWidgets<List<string>>(KMBombInfo.QUERYKEY_GET_PORTS)
                      .SelectMany(d => d["presentPorts"]).ToArray(),    // :485
            Modules = _byId.Select(kv => new ModuleView {
                Id = kv.Key, Type = TypeOf(kv.Value), Solved = kv.Value.Solved,
                Face = "front", Col = kv.Key - 1, Row = 0 }).ToArray() };
    }
```

`CONFIRM in-game:` indicator `["on"]` is the string `"True"/"False"` (per `FillEdgework` usage); if it is a bool/int, adjust the `Lit` parse.

- [ ] **Step 4: Self-review checkpoint**

- Every field read corresponds to something visible on the bomb (leakage).
- `Phase` strings are exactly `active`/`defused`/`exploded`.
- The `ReadBomb` module list carries identity only (visible state is omitted at bomb level — matches `Serializers.Bomb`).
- Commit (fork): `git commit -am "feat: UnityBombView reads + timer control"`.

---

### Task C4: `UnityBombView.ExecuteCommand` — route + capture rejection

Drive the module's `ComponentSolver.RespondToCommand` coroutine to completion (it already loops until strike/solve), capturing any chat feedback as the rejection reason.

**Files (fork):** Modify `Bridge/Unity/UnityBombView.cs`.

**Interfaces:**
- Consumes: `TwitchModule.Solver.RespondToCommand(user, command)` (`ComponentSolver.cs:37`), `IRCConnection.SendMessage` (`:695`).
- Produces: `IEnumerator ExecuteCommand(int id, string command)`; `string LastRejectionText`.

- [ ] **Step 1: Implement command routing + rejection capture**

```csharp
public partial class UnityBombView
{
    public string LastRejectionText { get; private set; }

    public System.Collections.IEnumerator ExecuteCommand(int id, string command)
    {
        LastRejectionText = null;
        var module = _byId[id];

        // Capture solver feedback (yielded "sendtochat..." -> IRCConnection.SendMessage,
        // ComponentSolver.cs:551/590) during this single-in-flight window.
        System.Action<string> capture = msg => LastRejectionText = msg;
        IRCConnection.OnBridgeChat += capture;   // CONFIRM hook (see note)
        try
        {
            // RespondToCommand runs the module command and loops until strike/solve
            // (ComponentSolver.cs:37/147), preserving Button hold/release timing.
            yield return module.Solver.RespondToCommand("bridge", command);
        }
        finally { IRCConnection.OnBridgeChat -= capture; }
    }
}
```

`CONFIRM in-game:` rejection capture mechanism. The cleanest seam is a small static event on `IRCConnection` raised inside `SendMessage` (`:703`): add `public static event System.Action<string> OnBridgeChat;` and raise it where messages would have gone to chat. (This is additive and keeps `SendMessage`'s signature.) If a module rejects by yielding `"sendtochaterror ..."` rather than calling `SendMessage`, also surface those strings — inspect `ComponentSolver.SendToTwitchChat` (`:551`).

- [ ] **Step 2: Self-review checkpoint**

- `ExecuteCommand` yields until the solver coroutine completes (so `Dispatcher` reads post-command deltas).
- Rejection text is captured only within the in-flight window and reset each call.
- No solution state is read — the result is computed by the core from deltas alone.
- Commit (fork): `git commit -am "feat: act command routing + rejection capture"`.

---

### Task C5: `UnityBombView.StartMission` — DMG UI launch

Launch a bomb from a text spec via DMG's UI (the only mechanism TP exposes), wait for spawn, re-assign ids.

**Files (fork):** Create `Bridge/Unity/MissionLauncher.cs`; modify `UnityBombView`.

**Interfaces:**
- Consumes: DMG launch logic (`Commands/DMGCommands.cs:21/37/68/70` — sets the DMG page InputField text and clicks Run via `PageNavigation` reflection).
- Produces: `IEnumerator StartMission(string spec)`.

- [ ] **Step 1: Implement the launcher**

```csharp
public partial class UnityBombView
{
    public System.Collections.IEnumerator StartMission(string spec)
    {
        yield return MissionLauncher.LaunchViaDmg(spec);   // drives the DMG page UI
        yield return MissionLauncher.WaitForBombSpawn();   // until TwitchGame.Instance.Modules is populated
        AssignIds();
        SetTimerRunning(false);                            // start paused; harness resumes during act
    }
}
```

`CONFIRM in-game:` `MissionLauncher.LaunchViaDmg` replicates `DMGCommands.Run` (`DMGCommands.cs:21`): reflect `PageNavigation` (`:37`), navigate to the DMG input page, set `Canvas/InputField.text = spec` (`:68`), invoke the `Run` button's `OnInteract()` (`:70`). Preconditions: DMG mod installed and the navigation able to reach the DMG page from the current state. `WaitForBombSpawn` polls `TwitchGame.Instance.Modules.Count > 0` and bomb setup completion, with a timeout that throws (surfaced by the harness as a failed `start_mission`). Document the fallback (static KMMission by name) in HANDOFF.md if DMG navigation proves unreliable.

- [ ] **Step 2: Self-review checkpoint**

- The coroutine returns only after the bomb is fully spawned and ids assigned.
- Timer starts paused.
- Commit (fork): `git commit -am "feat: start_mission via DMG UI launch"`.

---

### Task C6: Lifecycle event wiring

The act path (B5) already pushes events around a command. Add fallbacks for events that can occur outside an act window (e.g. a needy/auto strike, or detonation on timeout) so the harness still sees them.

**Files (fork):** Modify `Bridge/Unity/BridgeServer.cs`.

- [ ] **Step 1: Subscribe to TP notifications**

Wire TP's existing strike/solve/defuse/explode notifications (around `TwitchGame.cs:170`, `TwitchBomb` strike/solve) to push events via the `send` sink, guarded so an event already emitted by the act path isn't duplicated (track last-pushed strike count / solved set).

`CONFIRM in-game:` the exact TP notification hooks. For v1's timer-paused, turn-based bombs, out-of-act events are rare; if no clean hook exists, rely on the act-path events plus the post-act `status`, and note the limitation in HANDOFF.md.

- [ ] **Step 2: Self-review checkpoint**

- No duplicate events for the same strike/solve.
- Commit (fork): `git commit -am "feat: lifecycle event wiring"`.

---

## PART D — Integration (live, env-gated)

### Task D1: Live interaction suite (scripted-player vs the real bridge)

The deterministic, no-LLM suite that exercises the Unity adapter — the only layer unit tests can't reach. Written now; **skipped unless `BOMBENCH_LIVE_BRIDGE=1`** and the game+mod are running (run in Task D2).

**Files (this repo):** Create `tests/test_live_bridge.py`.

**Interfaces:**
- Consumes: `GameClient`, `play_solution` (A4). Reads the solution from the freshly-written `ktane.log`.

- [ ] **Step 1: Write the env-gated suite** (`tests/test_live_bridge.py`)

```python
"""Deterministic live-bridge interaction suite (no LLM).

Requires a running KTANE + bridge mod. Skipped unless BOMBENCH_LIVE_BRIDGE=1.
A failure here is a code bug in the mod/bridge, never model ability. This is the
only layer that exercises the Unity adapter (real serializer reads, command
routing, timer, DMG launch).
"""
from __future__ import annotations

import os
import pathlib

import pytest

from bombench.game_client import GameClient
from tests.scripted_player import play_solution

LIVE = os.environ.get("BOMBENCH_LIVE_BRIDGE") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="set BOMBENCH_LIVE_BRIDGE=1 with game+mod running")

HOST = os.environ.get("BOMBENCH_BRIDGE_HOST", "127.0.0.1")
PORT = int(os.environ.get("BOMBENCH_BRIDGE_PORT", "8765"))
KTANE_LOG = pathlib.Path(os.environ.get("BOMBENCH_KTANE_LOG", ""))

ALLOWLISTS = {
    "wires": {"id", "type", "solved", "wires"},
    "button": {"id", "type", "solved", "color", "label"},
    "keypad": {"id", "type", "solved", "symbols"},
}


@pytest.fixture
def client():
    c = GameClient(HOST, PORT)
    yield c
    c.close()


def _solution_from_log(module_type: str) -> list[str]:
    """Parse the correct command(s) for a freshly-spawned module from ktane.log.
    Implemented in D2 against real log lines; raises until then so the suite can't
    silently pass with a stub."""
    raise NotImplementedError("wire up ktane.log parsing in Task D2")


@pytest.mark.parametrize("spec,mtype", [("1*Wires", "wires"), ("1*Button", "button"),
                                        ("1*Keypad", "keypad")])
def test_observe_matches_allowlist(client, spec, mtype):
    client.start_mission(f"{spec} time:5:00")
    obs = client.observe(module_id=1)
    assert set(obs) == ALLOWLISTS[mtype]


@pytest.mark.parametrize("spec,mtype", [("1*Wires", "wires"), ("1*Button", "button"),
                                        ("1*Keypad", "keypad")])
def test_correct_act_defuses_single_module(client, spec, mtype):
    client.start_mission(f"{spec} time:5:00")
    assert play_solution(client, {1: _solution_from_log(mtype)}) == "defused"
    events = [e.event for e in client.pop_events()]
    assert "module_solved" in events and "bomb_defused" in events


def test_garbage_act_rejected_without_strike(client):
    client.start_mission("1*Wires time:5:00")
    client.set_timer(True)
    result = client.act(1, "wiggle it")
    client.set_timer(False)
    assert result["result"] == "rejected" and result["strikes"] == 0


def test_timer_frozen_between_acts(client):
    client.start_mission("1*Wires time:5:00")
    client.set_timer(False)
    t0 = client.observe()["timer"]
    client.observe()  # some wall-clock passes
    assert client.observe()["timer"] == t0


def test_combined_bomb_defuses(client):
    client.start_mission("1*Wires 1*Button 1*Keypad time:5:00")
    mods = {m["id"]: m["type"] for m in client.observe()["modules"]}
    solution = {mid: _solution_from_log(mtype) for mid, mtype in mods.items()}
    assert play_solution(client, solution) == "defused"
```

- [ ] **Step 2: Verify the suite is collected but skipped**

Run: `uv run pytest tests/test_live_bridge.py -v`
Expected: all tests SKIPPED (BOMBENCH_LIVE_BRIDGE unset). No import errors.

- [ ] **Step 3: Commit**

```bash
git add tests/test_live_bridge.py
git commit -m "test: env-gated live-bridge interaction suite (scripted-player)"
```

---

### Task D2: Build, run the live suite, record handoff

Build the mod in Unity, resolve the `CONFIRM in-game` items, run the live suite, and record results.

**Files (this repo):** Create/Modify `docs/bridge-mod/HANDOFF.md`.

- [ ] **Step 1: Resolve `CONFIRM in-game` items**

Grep the fork for `CONFIRM` (and review C1–C6). For each — visible-state getters (C3-2), timer freeze value (C3-1), indicator `on` parse (C3-3), rejection-capture hook (C4), DMG navigation (C5), event hooks (C6) — bind to the real members and record what each turned out to be in HANDOFF.md.

- [ ] **Step 2: Build in Unity**

Build `TwitchPlaysAssembly` (Unity, or `msbuild` with `$(GameFolder)` set to the KTANE install). Copy the DLL to `[KTANE]/mods/Twitch Plays/`. Fix compile errors (the real type mismatches the standalone core couldn't catch); note notable ones in HANDOFF.md. Do **not** open the Unity editor on GameObjects (avoids an asset-bundle rebuild).

- [ ] **Step 3: Run the C# core + Python suites (regression)**

Run: `dotnet test KtaneTwitchPlays/BridgeCore.Tests` → all green.
Run: `uv run pytest` → all green (live suite skipped).

- [ ] **Step 4: Run the live suite against the game**

Launch KTANE with the mod; navigate to the DMG page. Wire `_solution_from_log` (D1) to the real `ktane.log` format. Then:

Run: `BOMBENCH_LIVE_BRIDGE=1 BOMBENCH_KTANE_LOG=<path> uv run pytest tests/test_live_bridge.py -v`
Expected: all scenarios pass — per-module observe/allowlist, correct-act defuse with `module_solved`+`bomb_defused` events before the response, garbage rejected without strike, timer frozen, combined bomb defused.

- [ ] **Step 5: Model smoke test (optional, env-gated, plumbing only)**

With provider keys set, run one end-to-end Wires-only benchmark (cheap OpenRouter model) to shake out provider plumbing. This validates wiring, NOT bridge correctness — a model failure here is not a bridge bug.

- [ ] **Step 6: Record results and commit**

Fill in HANDOFF.md (resolved CONFIRM items, build notes, live-suite pass/fail, follow-ups). Commit in this repo:

```bash
git add docs/bridge-mod/HANDOFF.md
git commit -m "docs: bridge mod build + live verification results"
```

Tag the fork: `cd KtaneTwitchPlays && git tag bridge-mod-v1`.

---

## Self-Review (against the spec)

**Spec coverage:**
- Dispatcher-not-transport → B5 (core) + C1 (transport). POCO/`IBombView` seam → B1. Single-in-flight act → B5 (compute) + C4 (route). Timer control → C3. Per-module serializers/allowlist → B4 (shape) + C3-2 (read) + A3 (Python guard). Bomb serializer + edgework + id mapping → B4 + C3. DMG launch → C5. Lifecycle events → B5 + C6. `start_mission` (Python) → A1. Multi-module fake bridge → A2. Scripted-player → A4. Live interaction suite (the seam's gate) → D1/D2. Model smoke → D2-5.
- Risks (visible-state getters, DMG preconditions, timer freeze value, command completion, net35 build) → each is a `CONFIRM in-game` item resolved in D2.

**Placeholder scan:** No vague placeholders. `CONFIRM in-game` items are concrete (each names the exact component/member and citation) and resolved in D2. `_solution_from_log` deliberately raises `NotImplementedError` (not a silent stub) until wired against the real log in D2; the suite is env-gated so this never affects CI.

**Type/name consistency:** Wire-contract field names and the per-module allowlists are identical across the Python fake bridge (A2), Python leakage fixtures (A3), the C# core serializer tests (B4), and the live suite (D1). `Phase`/`bomb` strings (`active`/`defused`/`exploded`) match between `UnityBombView.Phase` (C3), `ActResult` (B3), and the wire contract. `IBombView` members defined in B1 are used unchanged in B5/C3/C4/C5.
```
