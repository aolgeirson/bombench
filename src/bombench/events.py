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
            for o in (json.loads(line)
                      for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
        ]
