# Bombench C# Bridge Mod Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The game-side bridge mod — a fork of Twitch Plays KTANE that swaps the IRC transport for a localhost TCP/JSON bridge speaking the harness wire contract — plus the harness-side `start_mission` support, multi-module fake bridge, and oracle integration test needed to drive and verify it.

**Architecture:** Per `docs/superpowers/specs/2026-06-23-bombench-csharp-mod-design.md`. The bridge is a request/response dispatcher (`observe`/`act`/`timer`/`status`/`start_mission`) layered over a transport swap inside `Helpers/IRCConnection.cs`. `act` routes through TP's existing solver path (single-act-in-flight, result computed from strike/solve deltas); the rest are direct state queries. Observation serializers emit allowlisted human-visible fields only.

**Tech Stack:** C# net35 / Mono (mod, references non-redistributable KTANE game DLLs); Newtonsoft.Json v6 (already a TP dependency); Python 3.12 + `uv` + `pytest` (harness). Dynamic Mission Generator (DMG) invoked by reflection for bomb launch.

## Global Constraints

- **Write-blind C#.** No KTANE install on the dev/CI machine. C# tasks (5–12) cannot be compiled or run here; they are authored against the recon doc's verified APIs, self-reviewed against the leakage allowlist, and validated on a build machine in Task 13. They have **no in-repo test cycle**.
- **Verified-API discipline.** In C# tasks, calls confirmed by `docs/superpowers/research/2026-06-11-tp-ktane-recon.md` are written inline. Calls NOT in the recon doc appear as explicit `VERIFY ON BUILD MACHINE` items naming the candidate API and the TP file to confirm it in — never as silent guesses.
- **Preserve untouched surfaces.** Keep `OnMessageReceived`/`SendMessage` signatures, all `ComponentSolver` subclasses, and every GameObject. No Unity-editor asset-bundle rebuild.
- **Leakage allowlist.** Every serializer emits a fixed, documented field set. A field not on the list cannot appear. Python tasks 2–4 guard this with fixtures (allowlist, not blocklist).
- **Python tasks** follow TDD, run `uv run pytest <file> -v` from repo root `/home/laptop-main/repos/ai/bombench`, must not hit the network, and commit after each green task.
- **Wire contract** (from `src/bombench/protocol.py`, `src/bombench/game_client.py`, `tests/fake_bridge.py`): one JSON object per line; request `{"id", "type", ...params}`; response `{"id", "ok", "data"?, "error"?}`; event `{"event", ...data}`. Act result: `{"result": "success"|"strike"|"rejected", "strikes": int, "bomb": "active"|"defused"|"exploded", "reason"?: str}`. Pushed event names: `module_solved`, `strike`, `bomb_defused`, `bomb_exploded`, written **before** the response that triggered them.

---

## File Structure

**Harness side (this repo, Python — TDD):**
```
src/bombench/game_client.py    # MODIFY: add start_mission()
tests/fake_bridge.py           # MODIFY: multi-module bombs from a mission spec; start_mission handler
tests/test_game_client.py      # MODIFY: start_mission round-trip
tests/test_fake_bridge.py      # MODIFY: Button/Keypad act + leakage; mission build
tests/oracle.py                # CREATE: scripted no-LLM agent that plays a known solution
tests/test_oracle.py           # CREATE: oracle drives extended fake bridge to defusal
```

**Game side (the fork, C# — review-only):**
```
TwitchPlaysAssembly/Src/
├── Helpers/IRCConnection.cs            # MODIFY: TcpListener + newline-JSON reader; drop SSL/IRC
├── Bridge/BridgeServer.cs              # CREATE: request dispatcher, main-thread pump, outbound writer
├── Bridge/ActExecutor.cs              # CREATE: single-in-flight act → delta-based result
├── Bridge/MissionLauncher.cs          # CREATE: start_mission via DMG reflection
├── Bridge/Serializers/BombSerializer.cs    # CREATE: edgework + module list
├── Bridge/Serializers/WiresSerializer.cs   # CREATE
├── Bridge/Serializers/ButtonSerializer.cs  # CREATE
└── Bridge/Serializers/KeypadSerializer.cs  # CREATE
docs/bridge-mod/HANDOFF.md             # CREATE (in this repo): build + verification checklist
```

The fork lives in a separate repo/checkout (TP is its own project); C# paths above are relative to the fork root. `docs/bridge-mod/HANDOFF.md` lives in **this** repo as the durable handoff record.

---

## PART A — Harness side (Python, TDD)

### Task 1: `start_mission` protocol support

**Files:**
- Modify: `src/bombench/game_client.py`
- Modify: `tests/fake_bridge.py` (minimal `start_mission` handler — generalized in Task 2)
- Test: `tests/test_game_client.py`

**Interfaces:**
- Consumes: `GameClient.request(type, **params)`, `FakeBridgeServer` (existing).
- Produces: `GameClient.start_mission(spec: str) -> dict` returning `{"modules": [{"id", "type", ...}, ...]}`.

- [ ] **Step 1: Write the failing test** (append to `tests/test_game_client.py`)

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

- [ ] **Step 4: Add a minimal fake-bridge handler** (`tests/fake_bridge.py`, in `_handle`, before the `else`)

```python
            elif req["type"] == "start_mission":
                data = self.bomb.start_mission(req["spec"])
```

And add to `FakeBomb` (temporary single-Wires behavior; Task 2 replaces it):

```python
    def start_mission(self, spec: str) -> dict[str, Any]:
        return {"modules": [{"id": 1, "type": "wires", "face": "front",
                             "position": [0, 0], "solved": self.solved}]}
```

- [ ] **Step 5: Run to verify it passes**

Run: `uv run pytest tests/test_game_client.py -v`
Expected: all passing (existing 5 + new 1 = 6)

- [ ] **Step 6: Commit**

```bash
git add src/bombench/game_client.py tests/fake_bridge.py tests/test_game_client.py
git commit -m "feat: start_mission protocol support"
```

---

### Task 2: Multi-module fake bridge from a mission spec

Generalize `FakeBomb` from one hard-coded Wires module to a set of modules built from a mission spec, each with its own visible-state serializer and `act` semantics. This mirrors what the real serializers expose so the harness's multi-module paths are exercised before the mod exists. Three strikes explode; the bomb is defused when all modules are solved.

**Files:**
- Modify: `tests/fake_bridge.py`
- Test: `tests/test_fake_bridge.py`

**Interfaces:**
- Produces: `FakeBomb(spec: str)` building modules of types `wires` | `button` | `keypad`; per-module `observe(module_id)`, `act(module_id, command)`; bomb-level `observe()` with a `modules` list; `start_mission(spec)` returning the composition.

- [ ] **Step 1: Write the failing tests** (replace the body of `tests/test_fake_bridge.py`)

```python
from tests.fake_bridge import FakeBomb


def test_default_spec_is_single_wires():
    bomb = FakeBomb()
    assert [m["type"] for m in bomb.observe()["modules"]] == ["wires"]


def test_multi_module_spec_assigns_sequential_ids():
    bomb = FakeBomb("1*Wires 1*Button 1*Keypad")
    mods = bomb.observe()["modules"]
    assert [(m["id"], m["type"]) for m in mods] == [
        (1, "wires"), (2, "button"), (3, "keypad")]


def test_wires_correct_cut_solves_only_that_module():
    bomb = FakeBomb("1*Wires 1*Button")
    assert bomb.act(1, "cut 3")["result"] == "success"
    assert bomb.observe()["state"] == "active"  # button still unsolved


def test_bomb_defuses_when_all_modules_solved():
    bomb = FakeBomb("1*Wires 1*Button")
    bomb.act(1, "cut 3")
    result = bomb.act(2, "tap")
    assert result["result"] == "success" and result["bomb"] == "defused"


def test_button_observation_shows_color_and_label_only():
    obs = FakeBomb("1*Button").observe(module_id=1)
    assert obs == {"id": 1, "type": "button", "solved": False,
                   "color": "red", "label": "HOLD"}


def test_keypad_observation_shows_symbols_only():
    obs = FakeBomb("1*Keypad").observe(module_id=1)
    assert obs == {"id": 1, "type": "keypad", "solved": False,
                   "symbols": ["copyright", "filledstar", "hollowstar", "smileyface"]}


def test_wrong_keypad_press_strikes():
    assert FakeBomb("1*Keypad").act(1, "press 4 3 2 1")["result"] == "strike"


def test_three_strikes_explode_across_modules():
    bomb = FakeBomb("1*Wires 1*Keypad")
    bomb.act(1, "cut 1")  # strike
    bomb.act(1, "cut 2")  # strike
    result = bomb.act(1, "cut 4")  # strike -> boom
    assert result["strikes"] == 3 and result["bomb"] == "exploded"
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_fake_bridge.py -v`
Expected: FAIL — `TypeError`/`AssertionError` (FakeBomb takes no spec; no button/keypad)

- [ ] **Step 3: Rewrite `tests/fake_bridge.py`**

```python
"""Scripted in-process bridge: the real wire protocol, no game, no Unity.

The leakage rule applies here too: observations describe only what a human
could see. Solution state (correct cut, correct press order) lives only inside
each module's act(); observe() never exposes it.
"""
from __future__ import annotations

import json
import socket
import threading
from typing import Any


class _Module:
    """Base: tracks solved-state and the visible fields observe() may expose."""

    type = "module"

    def __init__(self, module_id: int):
        self.id = module_id
        self.solved = False

    def observe(self) -> dict[str, Any]:
        raise NotImplementedError

    def act(self, command: str) -> str:
        """Return 'success' | 'strike' | 'rejected:<reason>'. Sets self.solved on success."""
        raise NotImplementedError


class _Wires(_Module):
    type = "wires"

    def __init__(self, module_id: int):
        super().__init__(module_id)
        self.wires = ["red", "blue", "yellow", "blue"]
        self._correct = "3"  # solution state — never exposed by observe()

    def observe(self) -> dict[str, Any]:
        return {"id": self.id, "type": "wires", "solved": self.solved,
                "wires": list(self.wires)}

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
        self._correct = "tap"  # solution state — never exposed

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
        self._correct = "press 2 4 1 3"  # solution state — never exposed

    def observe(self) -> dict[str, Any]:
        return {"id": self.id, "type": "keypad", "solved": self.solved,
                "symbols": list(self.symbols)}

    def act(self, command: str) -> str:
        if not command.startswith("press ") or sorted(command.split()[1:]) != list("1234"):
            return "rejected:expected 'press <four of 1-4>'"
        if command == self._correct:
            self.solved = True
            return "success"
        return "strike"


_MODULE_TYPES = {"Wires": _Wires, "Button": _Button, "Keypad": _Keypad}


def _parse_spec(spec: str) -> list[type[_Module]]:
    """'1*Wires 1*Button' -> [_Wires, _Button]. Bare 'Wires' counts as 1."""
    out: list[type[_Module]] = []
    for token in spec.split():
        token = token.split("time:")[0].strip()  # ignore time:/flags tokens
        if not token or "*" not in token and token not in _MODULE_TYPES:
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
        self.modules: dict[int, _Module] = {}
        for i, cls in enumerate(_parse_spec(spec), start=1):
            self.modules[i] = cls(i)
        self.strikes = 0
        self.timer = 300
        self.timer_running = False
        self.state = "active"  # "active" | "defused" | "exploded"

    def start_mission(self, spec: str) -> dict[str, Any]:
        self.__init__(spec)
        return {"modules": self._module_list()}

    def _module_list(self) -> list[dict[str, Any]]:
        return [{"id": m.id, "type": m.type, "face": "front",
                 "position": [m.id - 1, 0], "solved": m.solved}
                for m in self.modules.values()]

    def observe(self, module_id: int | None = None) -> dict[str, Any]:
        if module_id is None:
            return {
                "timer": self.timer, "strikes": self.strikes, "state": self.state,
                "serial": "AB3CD1", "batteries": 2,
                "indicators": [{"label": "FRK", "lit": True}], "ports": ["parallel"],
                "modules": self._module_list(),
            }
        if module_id not in self.modules:
            raise KeyError(f"no module {module_id}")
        return self.modules[module_id].observe()

    def act(self, module_id: int, command: str) -> dict[str, Any]:
        def result(kind: str, reason: str | None = None) -> dict[str, Any]:
            out: dict[str, Any] = {"result": kind, "strikes": self.strikes,
                                   "bomb": self.state}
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
                return events, {"id": req["id"], "ok": False,
                                "error": f"unknown type: {req['type']}"}
            return events, {"id": req["id"], "ok": True, "data": data}
        except KeyError as e:
            return events, {"id": req["id"], "ok": False, "error": str(e)}

    def close(self) -> None:
        self._sock.close()
```

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest tests/test_fake_bridge.py -v`
Expected: 8 passed

- [ ] **Step 5: Run the full suite — confirm no regressions**

Run: `uv run pytest`
Expected: all green (existing harness tests still pass against the generalized fake bridge).

- [ ] **Step 6: Commit**

```bash
git add tests/fake_bridge.py tests/test_fake_bridge.py
git commit -m "feat: multi-module fake bridge built from mission spec"
```

---

### Task 3: Button & Keypad leakage fixtures

The leakage rule is the highest-severity bug class. Lock the allowlist for the two new module types with dedicated fixtures: observations contain **exactly** the human-visible fields, and assert that no solution attribute leaks (the `_correct` field exists on the module object but must never appear in `observe()`).

**Files:**
- Test: `tests/test_leakage.py` (create)

**Interfaces:**
- Consumes: `FakeBomb` (Task 2).

- [ ] **Step 1: Write the failing tests** (`tests/test_leakage.py`)

```python
"""Allowlist leakage guards: observations expose only human-visible fields.

Allowlist (not blocklist): a new serializer field fails these tests by default,
forcing a deliberate decision about whether a human could see it.
"""
from tests.fake_bridge import FakeBomb

WIRES_ALLOWED = {"id", "type", "solved", "wires"}
BUTTON_ALLOWED = {"id", "type", "solved", "color", "label"}
KEYPAD_ALLOWED = {"id", "type", "solved", "symbols"}
BOMB_ALLOWED = {"timer", "strikes", "state", "serial", "batteries",
                "indicators", "ports", "modules"}


def test_wires_observation_is_exactly_allowlisted():
    assert set(FakeBomb("1*Wires").observe(1)) == WIRES_ALLOWED


def test_button_observation_is_exactly_allowlisted():
    assert set(FakeBomb("1*Button").observe(1)) == BUTTON_ALLOWED


def test_keypad_observation_is_exactly_allowlisted():
    assert set(FakeBomb("1*Keypad").observe(1)) == KEYPAD_ALLOWED


def test_bomb_observation_is_exactly_allowlisted():
    assert set(FakeBomb("1*Wires").observe()) == BOMB_ALLOWED


def test_no_solution_attribute_leaks_into_any_observation():
    bomb = FakeBomb("1*Wires 1*Button 1*Keypad")
    for module_id in (1, 2, 3):
        obs = bomb.observe(module_id)
        assert not any("correct" in k or "answer" in k for k in obs)
        assert "_correct" not in obs
```

- [ ] **Step 2: Run to verify behavior**

Run: `uv run pytest tests/test_leakage.py -v`
Expected: 5 passed (Task 2's serializers already satisfy the allowlist; these fixtures pin it so a future field addition fails loudly).

- [ ] **Step 3: Commit**

```bash
git add tests/test_leakage.py
git commit -m "test: Button/Keypad/bomb leakage allowlist fixtures"
```

---

### Task 4: Oracle integration harness

A scripted, no-LLM agent that plays a known solution through a `GameClient`. Against the real bridge it separates plumbing bugs from model ability; here it is unit-tested against a known-solution fake bomb. The oracle reads its move list from a solution mapping (in production, parsed from the archived `ktane.log`; in tests, supplied directly), proving the full observe → act → event → defusal loop over the real wire protocol.

**Files:**
- Create: `tests/oracle.py`
- Test: `tests/test_oracle.py`

**Interfaces:**
- Consumes: `GameClient` (`observe`, `act`, `set_timer`, `start_mission`, `pop_events`), `FakeBridgeServer(spec)`.
- Produces: `play_solution(client, solution: dict[int, list[str]]) -> str` returning the terminal bomb state (`"defused"` | `"exploded"`), driving the timer pause/resume around each act exactly as the orchestrator does.

- [ ] **Step 1: Write the failing tests** (`tests/test_oracle.py`)

```python
import pytest

from bombench.game_client import GameClient
from tests.fake_bridge import FakeBridgeServer
from tests.oracle import play_solution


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


def test_oracle_defuses_single_wires(connect):
    client = connect("1*Wires")
    assert play_solution(client, {1: ["cut 3"]}) == "defused"
    client.close()


def test_oracle_defuses_multi_module_bomb(connect):
    client = connect("1*Wires 1*Button 1*Keypad")
    state = play_solution(client, {1: ["cut 3"], 2: ["tap"], 3: ["press 2 4 1 3"]})
    assert state == "defused"
    client.close()


def test_oracle_surfaces_explosion(connect):
    client = connect("1*Wires")
    # Wrong solution: three bad cuts detonate the bomb.
    assert play_solution(client, {1: ["cut 1", "cut 2", "cut 4"]}) == "exploded"
    client.close()
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_oracle.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'tests.oracle'`

- [ ] **Step 3: Write `tests/oracle.py`**

```python
"""Scripted no-LLM agent: plays a known solution through the bridge protocol.

Against the real mod this separates plumbing correctness from model ability —
if the oracle can't defuse a bomb it knows the answer to, the bug is in the
mod or bridge, not the LLM. Run before any benchmark batch.
"""
from __future__ import annotations

from bombench.game_client import GameClient


def play_solution(client: GameClient, solution: dict[int, list[str]]) -> str:
    """Execute each module's commands in order, mirroring the orchestrator's
    timer discipline (timer runs only during act). Returns the terminal bomb
    state once defused/exploded, or the last-seen state if the solution runs out.
    """
    client.observe()  # bomb-level look, as a real defuser would begin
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

Run: `uv run pytest tests/test_oracle.py -v`
Expected: 3 passed

- [ ] **Step 5: Run the full suite**

Run: `uv run pytest`
Expected: all green.

- [ ] **Step 6: Commit**

```bash
git add tests/oracle.py tests/test_oracle.py
git commit -m "feat: oracle integration harness (no-LLM known-solution player)"
```

---

## PART B — Game side (C#, review-only, write-blind)

> **Read before starting Part B:** These tasks produce a fork of
> `github.com/samfundev/KtaneTwitchPlays`. They cannot be built or tested on this
> machine (Global Constraints). Each task ends with a **self-review checkpoint**, not a
> test run. Where an API is not confirmed in the recon doc, the step contains a
> `VERIFY ON BUILD MACHINE` item naming the candidate and the file to confirm it in —
> resolve every such item during Task 13 before claiming the mod works.

### Task 5: Fork and prepare the build

**Files:**
- Create: `docs/bridge-mod/HANDOFF.md` (this repo) — start the build/verification record.

- [ ] **Step 1: Fork and clone**

```bash
gh repo fork samfundev/KtaneTwitchPlays --clone --fork-name bombench-bridge
```

- [ ] **Step 2: Record the toolchain facts in `docs/bridge-mod/HANDOFF.md`**

```markdown
# Bridge Mod — Build & Verification Handoff

Fork of samfundev/KtaneTwitchPlays. Target: net35 / Mono. References game DLLs
from `[KTANE]/ktane_Data/Managed/` (not redistributable — build machine must have
KTANE installed). Newtonsoft.Json v6 ships with TP. BouncyCastle is removed with
the IRC transport.

## Build
1. Install KTANE locally; note the `ktane_Data/Managed/` path.
2. `msbuild TwitchPlaysAssembly/TwitchPlaysAssembly.csproj` (Mono on Linux works).
3. Copy the DLL into `[KTANE]/mods/Twitch Plays/` (csproj post-build handles non-Windows copy).
4. Do NOT open the Unity editor or modify GameObjects (would force an asset-bundle rebuild).

## Verification (fill in during Task 13)
- [ ] Bridge accepts a TCP connection on the configured port.
- [ ] Oracle test (tests/oracle.py against the real bridge) defuses a Wires/Button/Keypad bomb.
- [ ] Timer freezes between acts, runs during acts.
- [ ] Each serializer output matches its allowlist by inspection.
```

- [ ] **Step 3: Self-review checkpoint**

Confirm the fork builds **unmodified** on the build machine first (baseline), so later breakage is attributable to our changes. Record the baseline build result in HANDOFF.md. Commit the doc in this repo:

```bash
git add docs/bridge-mod/HANDOFF.md
git commit -m "docs: bridge mod build/verification handoff record"
```

---

### Task 6: Transport swap in `IRCConnection.cs`

Replace the Twitch transport with a localhost `TcpListener` and a newline-JSON reader, keeping `OnMessageReceived`/`SendMessage` signatures so downstream call sites are untouched.

**Files (in the fork):**
- Modify: `TwitchPlaysAssembly/Src/Helpers/IRCConnection.cs`

**Interfaces:**
- Produces: an inbound `Queue<string>` of raw JSON request lines (drained by `BridgeServer`, Task 7); a thread-safe `SendToBridge(string jsonLine)` used by the outbound writer.

- [ ] **Step 1: Remove the IRC/SSL machinery**

Delete the BouncyCastle `using`s, the SSL stream setup, the PING/PONG handler, and the PRIVMSG regex parsing. Keep the `IRCConnection` MonoBehaviour singleton (`IRCConnection.Instance`) and the `OnMessageReceived`/`SendMessage` members — only their *transport* changes.

`VERIFY ON BUILD MACHINE`: exact member names/visibility of `OnMessageReceived` (recon: `Func<IRCMessage, IEnumerator>`) and `SendMessage` in the current `IRCConnection.cs`. Preserve them verbatim.

- [ ] **Step 2: Replace `ConnectToIRC()` with a TcpListener**

```csharp
// Bridge transport: a single local client speaks newline-delimited JSON.
private TcpListener _listener;
private TcpClient _client;
private StreamReader _reader;
private StreamWriter _writer;
private readonly object _writeLock = new object();
private readonly Queue<string> _inbound = new Queue<string>();

private void StartBridge(int port)
{
    _listener = new TcpListener(IPAddress.Loopback, port);
    _listener.Start();
    new Thread(ReadLoop) { IsBackground = true }.Start();
}

private void ReadLoop()
{
    _client = _listener.AcceptTcpClient();
    _reader = new StreamReader(_client.GetStream(), Encoding.UTF8);
    _writer = new StreamWriter(_client.GetStream(), new UTF8Encoding(false)) { AutoFlush = true };
    string line;
    while ((line = _reader.ReadLine()) != null)
    {
        lock (_inbound) { _inbound.Enqueue(line); }
    }
}

// Drained on the main thread by BridgeServer.
public bool TryDequeueRequest(out string jsonLine)
{
    lock (_inbound)
    {
        if (_inbound.Count == 0) { jsonLine = null; return false; }
        jsonLine = _inbound.Dequeue();
        return true;
    }
}

public void SendToBridge(string jsonLine)
{
    lock (_writeLock) { _writer.WriteLine(jsonLine); }
}
```

`VERIFY ON BUILD MACHINE`: the bridge port source. Candidate: a TP mod-settings JSON field (TP already reads mod settings); else hard-code `8765` to match `config.toml`'s `bridge_port` default and document it in HANDOFF.md.

- [ ] **Step 3: Repoint the lifecycle**

Call `StartBridge(port)` where `ConnectToIRC()` was invoked (recon: `TwitchPlaysService.cs` subscribes `OnMessageReceived` at startup). Leave that subscription intact — the `act` path still flows through `OnMessageReceived`.

`VERIFY ON BUILD MACHINE`: the call site that previously started the IRC connection; replace it, do not add a second startup path.

- [ ] **Step 4: Self-review checkpoint**

- No remaining references to BouncyCastle, SSL, PING/PONG, or Twitch tags.
- `OnMessageReceived`/`SendMessage` signatures unchanged.
- Reader runs on a background thread; inbound is queued (not processed on the socket thread — Unity APIs are main-thread only).
- Commit in the fork: `git commit -am "feat: replace IRC transport with localhost TCP/JSON"`.

---

### Task 7: Bridge dispatcher and outbound framing (`BridgeServer.cs`)

A MonoBehaviour that drains the inbound queue on the main thread (Unity `Update`), dispatches by request `type`, and writes responses — with pushed events emitted **before** the triggering response.

**Files (in the fork):**
- Create: `TwitchPlaysAssembly/Src/Bridge/BridgeServer.cs`

**Interfaces:**
- Consumes: `IRCConnection.Instance.TryDequeueRequest`, `SendToBridge` (Task 6).
- Produces: dispatch hooks `HandleObserve`, `HandleAct`, `HandleTimer`, `HandleStatus`, `HandleStartMission` (filled by Tasks 8–12); `PushEvent(string name, object data)` and `Respond(long id, object data)` / `RespondError(long id, string error)` used by all handlers.

- [ ] **Step 1: Write the dispatcher**

```csharp
using System;
using System.Collections.Generic;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEngine;

public class BridgeServer : MonoBehaviour
{
    private void Update()
    {
        string line;
        while (IRCConnection.Instance.TryDequeueRequest(out line))
            Dispatch(line);
    }

    private void Dispatch(string line)
    {
        JObject req;
        try { req = JObject.Parse(line); }
        catch (Exception e) { Debug.LogError("[bridge] bad request line: " + e.Message); return; }

        long id = req.Value<long>("id");
        string type = req.Value<string>("type");
        try
        {
            switch (type)
            {
                case "observe":       HandleObserve(id, req); break;
                case "act":           HandleAct(id, req); break;
                case "timer":         HandleTimer(id, req); break;
                case "status":        HandleStatus(id, req); break;
                case "start_mission": HandleStartMission(id, req); break;
                default:              RespondError(id, "unknown type: " + type); break;
            }
        }
        catch (Exception e) { RespondError(id, e.Message); }
    }

    // Events MUST be written before the response that triggered them (wire contract).
    public void PushEvent(string name, object data)
    {
        var payload = JObject.FromObject(data ?? new { });
        payload["event"] = name;
        IRCConnection.Instance.SendToBridge(payload.ToString(Formatting.None));
    }

    public void Respond(long id, object data)
    {
        var resp = new JObject { ["id"] = id, ["ok"] = true,
                                 ["data"] = JToken.FromObject(data ?? new { }) };
        IRCConnection.Instance.SendToBridge(resp.ToString(Formatting.None));
    }

    public void RespondError(long id, string error)
    {
        var resp = new JObject { ["id"] = id, ["ok"] = false, ["error"] = error };
        IRCConnection.Instance.SendToBridge(resp.ToString(Formatting.None));
    }
}
```

- [ ] **Step 2: Register the MonoBehaviour and the bomb hooks**

Add `BridgeServer` to the same GameObject TP uses for its service singletons (recon: `TwitchPlaysService`). Subscribe TP's existing strike/solve/defuse/explode notifications to `PushEvent`.

`VERIFY ON BUILD MACHINE`: the strike/solve/defuse/explode notification surface. Candidates from recon: `TwitchGame` lifecycle hooks; `Bomb.NumStrikes` deltas; `KMBombModule.OnPass`/`OnStrike` per module. Wire each to `PushEvent("strike", new { strikes })`, `PushEvent("module_solved", new { module_id })`, `PushEvent("bomb_defused", null)`, `PushEvent("bomb_exploded", null)`.

- [ ] **Step 3: Self-review checkpoint**

- Inbound is drained only in `Update` (main thread).
- `PushEvent` precedes `Respond` in every handler that triggers an event (enforced in Task 8).
- One JSON object per line, no embedded newlines (`Formatting.None`).
- Commit in the fork: `git commit -am "feat: bridge request dispatcher and framing"`.

---

### Task 8: Action execution (`ActExecutor.cs`)

Single-act-in-flight: snapshot strikes + solved-count, route a synthesized TP command through the existing solver path, capture rejection text, then compute the result from the deltas.

**Files (in the fork):**
- Create: `TwitchPlaysAssembly/Src/Bridge/ActExecutor.cs`
- Modify: `BridgeServer.cs` (`HandleAct`)

**Interfaces:**
- Consumes: module-id↔module map (Task 11), `OnMessageReceived`/`SendMessage` (Task 6), `Bomb.NumStrikes` (recon-verified).
- Produces: `HandleAct(long id, JObject req)` emitting any event(s) then the act result dict.

- [ ] **Step 1: Implement the delta-based executor**

```csharp
using System.Collections;
using Newtonsoft.Json.Linq;

public class ActExecutor
{
    private string _rejectionText;  // captured from SendMessage during the in-flight window

    public IEnumerator Execute(BridgeServer bridge, long id, int moduleId, string command)
    {
        var module = ModuleRegistry.Get(moduleId);   // Task 11
        if (module == null) { bridge.RespondError(id, "no module " + moduleId); yield break; }

        int strikesBefore = BombState.Strikes;        // Task 9 wrapper over Bomb.NumStrikes
        bool solvedBefore = module.Solved;
        _rejectionText = null;

        // Route through TP's existing command path so Button hold/release timing
        // (encapsulated against the live timer) is preserved. Single-in-flight:
        // the harness pauses the timer and issues one act at a time.
        yield return RunTpCommand(module, command);

        int strikesAfter = BombState.Strikes;
        bool solvedAfter = module.Solved;

        string result;
        if (solvedAfter && !solvedBefore) result = "success";
        else if (strikesAfter > strikesBefore) result = "strike";
        else result = "rejected";

        if (result == "success")
            bridge.PushEvent("module_solved", new { module_id = moduleId });
        if (result == "strike")
            bridge.PushEvent("strike", new { strikes = strikesAfter });
        string bomb = BombState.Phase;  // "active" | "defused" | "exploded"
        if (bomb == "defused") bridge.PushEvent("bomb_defused", null);
        if (bomb == "exploded") bridge.PushEvent("bomb_exploded", null);

        var data = new JObject { ["result"] = result, ["strikes"] = strikesAfter, ["bomb"] = bomb };
        if (result == "rejected") data["reason"] = _rejectionText ?? "command rejected";
        bridge.Respond(id, data);
    }
}
```

- [ ] **Step 2: Route the command and capture rejection text**

`VERIFY ON BUILD MACHINE`: `RunTpCommand`. Recon facts to build on:
- Solvers implement `RespondToCommandInternal()` as a Unity coroutine, dispatched from `ComponentSolver.cs`; modules are addressed by TP position codes.
- Rejection/feedback is emitted via yielded `"sendtochat..."` strings and `IRCConnection.SendMessage`.

Confirm the exact entry point that takes a command string for a given module and yields until completion (candidate: the per-module command handler invoked by `TwitchModule`/`CommandQueue`). Tap `SendMessage` output during the in-flight window into `_rejectionText`. Because exactly one act is in flight, no correlation id is needed.

- [ ] **Step 3: Wire `HandleAct`** (`BridgeServer.cs`)

```csharp
    private void HandleAct(long id, JObject req)
    {
        int moduleId = req.Value<int>("module_id");
        string command = req.Value<string>("command");
        StartCoroutine(new ActExecutor().Execute(this, id, moduleId, command));
    }
```

- [ ] **Step 4: Self-review checkpoint**

- Result derives from observed deltas, never from inspecting solution state.
- Events are pushed before `Respond` (contract).
- `rejected` carries a reason; `success`/`strike` do not require one.
- Commit in the fork: `git commit -am "feat: single-in-flight act executor"`.

---

### Task 9: Bomb state wrapper and timer control

A thin read-side wrapper over the live bomb plus the `timer` handler.

**Files (in the fork):**
- Create: `TwitchPlaysAssembly/Src/Bridge/BombState.cs`
- Modify: `BridgeServer.cs` (`HandleTimer`, `HandleStatus`)

**Interfaces:**
- Produces: `BombState.Strikes`, `BombState.Phase` (`"active"|"defused"|"exploded"`), `BombState.TimeRemaining`, `BombState.SetTimerRunning(bool)`.

- [ ] **Step 1: Implement `BombState`**

```csharp
public static class BombState
{
    public static int Strikes => CurrentBomb.NumStrikes;            // recon-verified field
    public static float TimeRemaining => CurrentBomb.GetTimer().TimeRemaining;  // recon-verified

    public static string Phase
    {
        get
        {
            if (CurrentBomb.HasDetonated) return "exploded";
            if (CurrentBomb.IsSolved) return "defused";
            return "active";
        }
    }

    // Timer pause = freeze the countdown without pausing the simulation (recon-verified public API).
    public static void SetTimerRunning(bool running)
        => CurrentBomb.GetTimer().SetRateModifier(running ? 1f : 0f);
}
```

`VERIFY ON BUILD MACHINE`:
- `CurrentBomb` accessor — how TP reaches the active `Bomb` (candidate: `TwitchGame`/`TwitchBomb`'s bomb reference). Recon confirms `Bomb.NumStrikes`, `NumStrikesToLose`, `GetTimer().TimeRemaining`, and `TimerComponent.SetRateModifier(float)` exist and are public.
- `HasDetonated` / `IsSolved` phase predicates — candidates near `NumStrikes`/`NumStrikesToLose`; else derive (`NumStrikes >= NumStrikesToLose` → exploded; all modules solved → defused).

- [ ] **Step 2: Wire `HandleTimer` and `HandleStatus`** (`BridgeServer.cs`)

```csharp
    private void HandleTimer(long id, JObject req)
    {
        bool running = req.Value<bool>("running");
        BombState.SetTimerRunning(running);
        Respond(id, new { running });
    }

    private void HandleStatus(long id, JObject req)
        => Respond(id, new { state = BombState.Phase, strikes = BombState.Strikes });
```

- [ ] **Step 3: Self-review checkpoint**

- `SetRateModifier(0)` freezes the countdown but does not pause module simulation (Button release timing still works during an act, when the timer is set running).
- `Phase` strings match the wire contract exactly.
- Commit in the fork: `git commit -am "feat: bomb state wrapper and timer control"`.

---

### Task 10: Per-module observation serializers

One serializer per v1 module type, each emitting **only** its allowlisted human-visible fields (mirroring the fake bridge's module observations from Task 2).

**Files (in the fork):**
- Create: `Bridge/Serializers/WiresSerializer.cs`, `ButtonSerializer.cs`, `KeypadSerializer.cs`

**Interfaces:**
- Produces: `Serialize(module) -> JObject` per type. Allowlists (must match Task 3 fixtures):
  - wires: `{id, type:"wires", solved, wires:[color...]}`
  - button: `{id, type:"button", solved, color, label}`
  - keypad: `{id, type:"keypad", solved, symbols:[name...]}`

- [ ] **Step 1: Write the serializers (allowlist shape fixed; field reads to verify)**

```csharp
// WiresSerializer
public static JObject SerializeWires(BridgeModule m)
{
    var wires = new JArray();
    foreach (var w in m.WireColors())          // VERIFY: read visible wire colors only
        wires.Add(w);
    return new JObject { ["id"] = m.Id, ["type"] = "wires",
                         ["solved"] = m.Solved, ["wires"] = wires };
}

// ButtonSerializer
public static JObject SerializeButton(BridgeModule m)
    => new JObject { ["id"] = m.Id, ["type"] = "button", ["solved"] = m.Solved,
                     ["color"] = m.ButtonColor(), ["label"] = m.ButtonLabel() };

// KeypadSerializer
public static JObject SerializeKeypad(BridgeModule m)
{
    var symbols = new JArray();
    foreach (var s in m.KeypadSymbols()) symbols.Add(s);   // VERIFY: visible symbol names only
    return new JObject { ["id"] = m.Id, ["type"] = "keypad",
                         ["solved"] = m.Solved, ["symbols"] = symbols };
}
```

`VERIFY ON BUILD MACHINE`: the visible-state reads (`WireColors`, `ButtonColor`/`ButtonLabel`, `KeypadSymbols`) against each vanilla module's component (recon: vanilla solvers live in `ComponentSolvers/Vanilla/`; the underlying KMModule components hold the rendered colors/labels/symbols). **Read only what renders on the module face — never the solver's computed answer.**

- [ ] **Step 2: Self-review checkpoint (leakage)**

- For each serializer, list every field read and confirm a human at the bomb could see it. A wire's *position* and *color* are visible; "which wire is correct" is not.
- The emitted key set must equal the Task 3 allowlist exactly — no extra fields.
- Commit in the fork: `git commit -am "feat: Wires/Button/Keypad observation serializers"`.

---

### Task 11: Module registry and bomb serializer

Assign stable integer ids by spawn-enumeration order, map id→module for `act`/`observe`, and serialize the bomb-level view (edgework + module list).

**Files (in the fork):**
- Create: `Bridge/Serializers/BombSerializer.cs`, `Bridge/ModuleRegistry.cs`
- Modify: `BridgeServer.cs` (`HandleObserve`)

**Interfaces:**
- Consumes: per-module serializers (Task 10), `BombState` (Task 9).
- Produces: `ModuleRegistry.Build()` (called after spawn), `ModuleRegistry.Get(int id) -> BridgeModule`, `BombSerializer.Serialize() -> JObject`; `HandleObserve` returning bomb-level or per-module data.

- [ ] **Step 1: Module registry**

```csharp
public static class ModuleRegistry
{
    private static readonly Dictionary<int, BridgeModule> _byId = new Dictionary<int, BridgeModule>();

    // Called once after the bomb finishes spawning (Task 12). Ids are 1-based,
    // assigned in solvable-module enumeration order, stable for the run.
    public static void Build(IEnumerable<object> solvableModules)
    {
        _byId.Clear();
        int id = 1;
        foreach (var raw in solvableModules)
            _byId[id] = new BridgeModule(id++, raw);   // VERIFY: BridgeModule wraps TP's module type
    }

    public static BridgeModule Get(int id)
        => _byId.TryGetValue(id, out var m) ? m : null;

    public static IEnumerable<BridgeModule> All => _byId.Values;
}
```

`VERIFY ON BUILD MACHINE`: the solvable-module list source and ordering. Recon: TP exposes solvable/solved module id lists; `TwitchGame` instantiates `TwitchModule` per module. `BridgeModule` wraps whatever TP module object carries the type, face, position, solved-flag, and the visible-state reads Task 10 needs. Confirm enumeration order is deterministic per spawn.

- [ ] **Step 2: Bomb serializer**

```csharp
public static class BombSerializer
{
    public static JObject Serialize()
    {
        var modules = new JArray();
        foreach (var m in ModuleRegistry.All)
            modules.Add(new JObject { ["id"] = m.Id, ["type"] = m.Type, ["face"] = m.Face,
                                      ["position"] = new JArray(m.Col, m.Row),
                                      ["solved"] = m.Solved });
        return new JObject {
            ["timer"] = BombState.TimeRemaining,
            ["strikes"] = BombState.Strikes,
            ["state"] = BombState.Phase,
            ["serial"] = Edgework.Serial(),                 // VERIFY (below)
            ["batteries"] = Edgework.BatteryCount(),
            ["indicators"] = Edgework.Indicators(),         // [{label, lit}]
            ["ports"] = Edgework.Ports(),                   // [name...]
            ["modules"] = modules,
        };
    }
}
```

`VERIFY ON BUILD MACHINE`: structured edgework reads. Recon: TP's `TwitchBomb.FillEdgework()` queries `KMBombInfo`/`WidgetManager` for serial, batteries-per-holder, indicators `{label, on}`, ports-per-plate, plus extended widgets. Reuse those **query keys** (not the precomputed `EdgeworkText.text` blob) so fields stay structured. Map indicator `on`→`lit`.

- [ ] **Step 3: Wire `HandleObserve`** (`BridgeServer.cs`)

```csharp
    private void HandleObserve(long id, JObject req)
    {
        var moduleToken = req["module_id"];
        if (moduleToken == null || moduleToken.Type == JTokenType.Null)
        {
            Respond(id, BombSerializer.Serialize());
            return;
        }
        var module = ModuleRegistry.Get((int)moduleToken);
        if (module == null) { RespondError(id, "no module " + (int)moduleToken); return; }
        Respond(id, module.SerializeVisible());   // dispatches to the Task 10 serializer by type
    }
```

- [ ] **Step 4: Self-review checkpoint**

- Bomb-level allowlist equals the Task 3 `BOMB_ALLOWED` set exactly.
- `position` is `[col, row]` consistently with the fake bridge.
- Ids are assigned once at spawn and never reused.
- Commit in the fork: `git commit -am "feat: module registry and bomb-level serializer"`.

---

### Task 12: Mission launch via DMG (`MissionLauncher.cs`)

`start_mission` builds a bomb from a text spec via the Dynamic Mission Generator (invoked by reflection, as TP's `DMGCommands.cs` does), waits for spawn, builds the registry, and returns the composition.

**Files (in the fork):**
- Create: `Bridge/MissionLauncher.cs`
- Modify: `BridgeServer.cs` (`HandleStartMission`)

**Interfaces:**
- Consumes: `ModuleRegistry.Build` (Task 11), `BombSerializer` module-list shape.
- Produces: `HandleStartMission(long id, JObject req)` returning `{modules:[...]}` after the bomb is live.

- [ ] **Step 1: Implement the launcher (coroutine: launch → await spawn → build registry)**

```csharp
using System.Collections;
using Newtonsoft.Json.Linq;

public class MissionLauncher
{
    public IEnumerator Launch(BridgeServer bridge, long id, string spec)
    {
        // DMG accepts a text mission spec like "3*Wires time:5:00 5X".
        bool started = DmgReflect.StartMission(spec);   // VERIFY (below)
        if (!started) { bridge.RespondError(id, "DMG rejected spec: " + spec); yield break; }

        yield return WaitForBombSpawn();                // VERIFY (below)

        ModuleRegistry.Build(DmgReflect.SolvableModules());
        var modules = new JArray();
        foreach (var m in ModuleRegistry.All)
            modules.Add(new JObject { ["id"] = m.Id, ["type"] = m.Type, ["face"] = m.Face,
                                      ["position"] = new JArray(m.Col, m.Row), ["solved"] = false });

        BombState.SetTimerRunning(false);  // start paused — harness resumes only during act
        bridge.Respond(id, new JObject { ["modules"] = modules });
    }
}
```

`VERIFY ON BUILD MACHINE`:
- `DmgReflect.StartMission` — the reflection entry point into DMG. Recon: TP integrates DMG via `DMGCommands.cs` by reflection; confirm the method/type names against the installed DMG version (`github.com/red031000/ktane-DynamicMissionGenerator`). Fallback (documented in HANDOFF.md): static KMMission asset selected by name.
- `WaitForBombSpawn` — yield until modules exist and are interactable. Candidate: poll TP's solvable-module list until non-empty and the bomb's setup completes; cap with a timeout that `RespondError`s.

- [ ] **Step 2: Wire `HandleStartMission`** (`BridgeServer.cs`)

```csharp
    private void HandleStartMission(long id, JObject req)
        => StartCoroutine(new MissionLauncher().Launch(this, id, req.Value<string>("spec")));
```

- [ ] **Step 3: Self-review checkpoint**

- The response is sent only after the bomb is fully spawned and the registry is built.
- The timer starts paused.
- Returned composition matches `BombSerializer`'s module shape.
- Commit in the fork: `git commit -am "feat: start_mission via DMG reflection"`.

---

### Task 13: Build, oracle run, and handoff verification

The single place the write-blind C# meets a real machine. Resolve every `VERIFY ON BUILD MACHINE` item, build the DLL, and run the oracle end-to-end.

**Files:**
- Modify: `docs/bridge-mod/HANDOFF.md` (this repo) — record results.

- [ ] **Step 1: Resolve all VERIFY items**

Grep the fork for `VERIFY` markers (and review Tasks 6–12 here). For each, confirm the real API name/signature against the installed TP/DMG/game DLLs and replace the candidate with the verified call. Record each resolution (what it actually was) in HANDOFF.md.

- [ ] **Step 2: Build the DLL**

Run (on the build machine): `msbuild TwitchPlaysAssembly/TwitchPlaysAssembly.csproj`
Expected: builds against `ktane_Data/Managed/` DLLs; output DLL copied into `[KTANE]/mods/Twitch Plays/`.
Fix compile errors (these are the real type-mismatches the write-blind authoring couldn't catch); record notable ones in HANDOFF.md.

- [ ] **Step 3: Launch KTANE and connect the harness**

Start KTANE with the mod; from this repo, point a `GameClient` at the bridge port. Run a smoke sequence: `start_mission("1*Wires time:5:00")`, `observe()`, confirm a bomb-level dict with one wires module and structured edgework.

- [ ] **Step 4: Run the oracle against the real bridge**

Adapt `tests/oracle.py` to read the actual solution from the freshly archived `ktane.log` (the production path), then `play_solution` through the live bridge. Expected: the bomb defuses; the harness receives `module_solved` then `bomb_defused` events before the final act response.
Repeat for `1*Button` and `1*Keypad`, then a combined `1*Wires 1*Button 1*Keypad`.

- [ ] **Step 5: Verify timer pause and leakage by inspection**

- Confirm the displayed countdown is frozen between acts and advances only during an act.
- Capture one observation per module type from the live bridge and diff its key set against the Task 3 allowlists — they must match exactly.

- [ ] **Step 6: Record results and commit**

Fill in the HANDOFF.md verification checklist with pass/fail and any follow-ups. Commit in this repo:

```bash
git add docs/bridge-mod/HANDOFF.md
git commit -m "docs: bridge mod build + oracle verification results"
```

Tag the fork: `git tag bridge-mod-v1 && git push --tags`.

---

## Self-Review (against the spec)

**Spec coverage:**
- Transport swap → Task 6. Dispatcher/framing → Task 7. Single-in-flight act → Task 8. Timer control → Task 9. Per-module serializers → Task 10. Bomb serializer + module-id mapping → Task 11. DMG mission launch → Task 12. Lifecycle events → Tasks 7 (wiring) + 8 (emission). Leakage allowlist → Tasks 3 (Python guard) + 10/11 (C# self-review). Handoff verification → Task 13.
- Harness-side: `start_mission` → Task 1. Extended multi-module fake bridge → Task 2. Button/Keypad leakage fixtures → Task 3. Oracle harness → Task 4.
- Risks from the spec (command-completion hook, DMG reflection surface, module-id stability, widget query completeness, net35 build) → each is an explicit `VERIFY ON BUILD MACHINE` item resolved in Task 13.

**Placeholder scan:** No vague placeholders. `VERIFY ON BUILD MACHINE` items are deliberate, concrete verification tasks (each names a candidate API and the file to confirm it in) demanded by the write-blind constraint, not lazy gaps — they are the honest representation of what cannot be confirmed without a build machine.

**Type consistency:** Wire-contract field names (`result`/`strikes`/`bomb`/`reason`; event names; `{id, type, face, position, solved}`; per-module allowlists) are identical across the fake bridge (Task 2), the leakage fixtures (Task 3), and the C# serializers (Tasks 10–11). `BombState.Phase` strings (`active`/`defused`/`exploded`) match the `bomb` field values.
