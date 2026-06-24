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

    def start_mission(self, spec: str) -> dict[str, Any]:
        return {"modules": [{"id": 1, "type": "wires", "face": "front",
                             "position": [0, 0], "solved": self.solved}]}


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
