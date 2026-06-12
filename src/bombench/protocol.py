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
        return (
            json.dumps({"id": self.id, "type": self.type, **self.params}) + "\n"
        ).encode()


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
    return Response(
        id=obj["id"], ok=obj["ok"], data=obj.get("data", {}), error=obj.get("error")
    )
