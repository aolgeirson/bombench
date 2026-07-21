"""TCP client for the bridge protocol — the only component that knows the wire format."""

from __future__ import annotations

import socket
from typing import Any

from bombench.errors import InfrastructureError
from bombench.protocol import GameEvent, Request, parse_line


class GameError(InfrastructureError):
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

    def start_mission(self, spec: str) -> dict[str, Any]:
        return self.request("start_mission", spec=spec)

    def set_timer(self, running: bool) -> None:
        self.request("timer", running=running)

    def status(self) -> dict[str, Any]:
        return self.request("status")

    def pop_events(self) -> list[GameEvent]:
        events, self._events = self._events, []
        return events

    def close(self) -> None:
        self._sock.close()
