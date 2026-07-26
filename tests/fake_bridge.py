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


_MODULE_TYPES = {"Wires": _Wires, "BigButton": _Button, "Keypad": _Keypad}


def _parse_spec(spec: str) -> list[type[_Module]]:
    """'1*Wires 1*BigButton' -> [_Wires, _Button]. Bare 'Wires' counts as 1; flags ignored."""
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
            elif req["type"] == "timer":
                self.bomb.timer_running = req["running"]
                data = {"running": self.bomb.timer_running}
            elif req["type"] == "status":
                data = {"state": self.bomb.state, "strikes": self.bomb.strikes}
            elif req["type"] == "start_mission":
                data = self.bomb.start_mission(req["spec"])
            else:
                return events, {"id": req["id"], "ok": False,
                                "error": f"unknown type: {req['type']}"}
            return events, {"id": req["id"], "ok": True, "data": data}
        except KeyError as e:
            return events, {"id": req["id"], "ok": False, "error": str(e)}

    def close(self) -> None:
        self._sock.close()
