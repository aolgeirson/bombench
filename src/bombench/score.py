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


def _usage_totals(events: list) -> tuple[dict, dict]:
    """Sum llm_call token/cost telemetry overall and per agent."""
    totals = {"input_tokens": 0, "output_tokens": 0, "cost": 0.0, "llm_calls": 0}
    by_agent: dict[str, dict] = {}
    for e in events:
        if e.type != "llm_call":
            continue
        usage = e.data.get("usage") or {}
        it = usage.get("input_tokens", 0) or 0
        ot = usage.get("output_tokens", 0) or 0
        cost = usage.get("cost", 0.0) or 0.0
        totals["input_tokens"] += it
        totals["output_tokens"] += ot
        totals["cost"] += cost
        totals["llm_calls"] += 1
        agent = by_agent.setdefault(
            e.data.get("agent", "unknown"),
            {"input_tokens": 0, "output_tokens": 0, "cost": 0.0, "calls": 0},
        )
        agent["input_tokens"] += it
        agent["output_tokens"] += ot
        agent["cost"] += cost
        agent["calls"] += 1
    return totals, by_agent


def score_run(run_dir: Path) -> dict:
    events = EventLog.read(run_dir / "events.jsonl")
    run_start = next(e for e in events if e.type == "run_start")
    total = run_start.data["modules"]
    end = next(e.data["reason"] for e in events if e.type == "session_end")
    rounds = next((e.round for e in events if e.type == "session_end"), None)
    # action_result is the canonical strike source; "strike" game_event
    # rows are informational and must not be counted (double-count risk).
    strikes = sum(1 for e in events
                  if e.type == "action_result" and e.data["result"] == "strike")
    solved = sum(1 for e in events
                 if e.type == "game_event" and e.data["event"] == "module_solved")
    totals, by_agent = _usage_totals(events)
    if end == "aborted":
        score = None
    elif end == "defused":
        score = DEFUSED_BASE - DEFUSED_STRIKE_PENALTY * strikes
    else:
        progress = solved / total if total else 0.0
        score = progress * FAILED_MAX - FAILED_STRIKE_PENALTY * strikes
    return {
        "score": score,
        "end": end,
        "strikes": strikes,
        "solved_modules": solved,
        "total_modules": total,
        "input_tokens": totals["input_tokens"],
        "output_tokens": totals["output_tokens"],
        "cost": totals["cost"],
        "llm_calls": totals["llm_calls"],
        "rounds": rounds,
        "mission": run_start.data.get("mission"),
        "by_agent": by_agent,
    }


def write_summary(run_dir: Path, result: dict) -> None:
    """Persist the scored result as summary.json in the run directory."""
    (run_dir / "summary.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )


def main() -> None:
    run_dir = Path(sys.argv[1])
    result = score_run(run_dir)
    write_summary(run_dir, result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
