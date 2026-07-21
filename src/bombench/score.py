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
    # action_result is the canonical strike source; "strike" game_event
    # rows are informational and must not be counted (double-count risk).
    strikes = sum(1 for e in events
                  if e.type == "action_result" and e.data["result"] == "strike")
    solved = sum(1 for e in events
                 if e.type == "game_event" and e.data["event"] == "module_solved")
    if end == "aborted":
        return {"score": None, "end": "aborted", "strikes": strikes,
                "solved_modules": solved, "total_modules": total}
    if end == "defused":
        score = DEFUSED_BASE - DEFUSED_STRIKE_PENALTY * strikes
    else:
        progress = solved / total if total else 0.0
        score = progress * FAILED_MAX - FAILED_STRIKE_PENALTY * strikes
    return {"score": score, "end": end, "strikes": strikes,
            "solved_modules": solved, "total_modules": total}


def main() -> None:
    print(json.dumps(score_run(Path(sys.argv[1])), indent=2))


if __name__ == "__main__":
    main()
