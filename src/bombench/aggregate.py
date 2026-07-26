"""Aggregate scores across many run directories.

Usage: uv run python -m bombench.aggregate <runs_parent_or_dirs...> [--out DIR]
"""
from __future__ import annotations

import csv
import re
import sys
import tomllib
from pathlib import Path
from statistics import mean

from bombench.score import score_run

_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2})")

_CSV_COLUMNS = ["run", "timestamp", "mission", "model",
                "end", "strikes", "solved", "total", "score"]


def _run_metadata(run_dir: Path) -> tuple[str, str, str, str]:
    name = run_dir.name
    m = _TS_RE.match(name)
    timestamp = m.group(1) if m else name
    mission = ""
    model = ""
    config_path = run_dir / "config.toml"
    if config_path.exists():
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
        mission = raw.get("run", {}).get("mission", "")
        model = raw.get("defuser", {}).get("model", "")
    if not mission:
        from bombench.events import EventLog
        for e in EventLog.read(run_dir / "events.jsonl"):
            if e.type == "run_start":
                mission = e.data.get("mission", "")
                break
    return name, timestamp, mission, model


def aggregate(run_dirs: list[Path]) -> dict:
    rows = []
    # AI: every end reason score_run can emit gets its own bucket; end_session
    # is a scored outcome, not an abort, so it must not fall through to aborted.
    counts = {"defused": 0, "exploded": 0, "capped": 0,
              "end_session": 0, "aborted": 0}
    unknown = 0
    for run_dir in run_dirs:
        result = score_run(run_dir)
        end = result["end"]
        if end in counts:
            counts[end] += 1
        else:
            unknown += 1
        if result["score"] is None:
            continue
        name, timestamp, mission, model = _run_metadata(run_dir)
        rows.append({
            "run": name, "timestamp": timestamp, "mission": mission,
            "model": model, "end": end, "strikes": result["strikes"],
            "solved": result["solved_modules"], "total": result["total_modules"],
            "score": result["score"],
        })
    scored = [r["score"] for r in rows]
    return {
        "rows": rows,
        "defused_count": counts["defused"],
        "exploded_count": counts["exploded"],
        "capped_count": counts["capped"],
        "end_session_count": counts["end_session"],
        "aborted_count": counts["aborted"] + unknown,
        "mean_score": mean(scored) if scored else None,
        "defusal_rate": (counts["defused"] / len(run_dirs)) if run_dirs else 0.0,
        "mean_strikes": mean(r["strikes"] for r in rows) if rows else 0,
        "mean_solved_modules": mean(r["solved"] for r in rows) if rows else 0,
    }


def _collect_run_dirs(args: list[str]) -> list[Path]:
    run_dirs: list[Path] = []
    for arg in args:
        p = Path(arg)
        if (p / "events.jsonl").exists():
            run_dirs.append(p)
        else:
            for child in sorted(p.iterdir()):
                if child.is_dir() and (child / "events.jsonl").exists():
                    run_dirs.append(child)
    return run_dirs


def _write_csv(rows: list[dict], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=_CSV_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _leaderboard(rows: list[dict]) -> list[dict]:
    """Per-model rollup over scored rows, best mean_score first.

    Grouped by the (defuser) ``model`` column. Aborted runs carry no score and
    are absent from ``rows``, so counts here are over scored runs only.
    """
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["model"], []).append(r)
    board = [{
        "model": model,
        "runs": len(grp),
        "defused": sum(1 for r in grp if r["end"] == "defused"),
        "mean_score": mean(r["score"] for r in grp),
        "mean_strikes": mean(r["strikes"] for r in grp),
        "mean_solved": mean(r["solved"] for r in grp),
    } for model, grp in groups.items()]
    board.sort(key=lambda g: g["mean_score"], reverse=True)
    return board


def _render_markdown(summary: dict) -> str:
    lines = ["# Benchmark summary", ""]
    lines.append("| run | timestamp | mission | model | end | strikes | solved | total | score |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for r in summary["rows"]:
        lines.append(
            f"| {r['run']} | {r['timestamp']} | {r['mission']} | {r['model']} | "
            f"{r['end']} | {r['strikes']} | {r['solved']} | {r['total']} | {r['score']} |")
    lines.append("")
    mean_score = summary["mean_score"]
    lines.extend([
        "## Headline stats",
        "",
        f"- runs (non-aborted): {len(summary['rows'])}",
        f"- defused: {summary['defused_count']}",
        f"- exploded: {summary['exploded_count']}",
        f"- capped: {summary['capped_count']}",
        f"- end_session: {summary['end_session_count']}",
        f"- aborted: {summary['aborted_count']}",
        f"- defusal_rate: {summary['defusal_rate']:.3f}",
        f"- mean_score: {mean_score:.3f}" if mean_score is not None else "- mean_score: n/a",
        f"- mean_strikes: {summary['mean_strikes']:.3f}",
        f"- mean_solved_modules: {summary['mean_solved_modules']:.3f}",
        "",
    ])
    board = _leaderboard(summary["rows"])
    if len(board) > 1:
        lines.extend([
            "## Per-model leaderboard",
            "",
            "_Over scored runs (aborted runs excluded)._",
            "",
            "| model | runs | defused | mean_score | mean_strikes | mean_solved |",
            "|---|---|---|---|---|---|",
        ])
        for g in board:
            lines.append(
                f"| {g['model']} | {g['runs']} | {g['defused']} | "
                f"{g['mean_score']:.3f} | {g['mean_strikes']:.3f} | "
                f"{g['mean_solved']:.3f} |")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    out_dir: Path | None = None
    if "--out" in args:
        i = args.index("--out")
        out_dir = Path(args[i + 1])
        del args[i:i + 2]
    run_dirs = _collect_run_dirs(args)
    summary = aggregate(run_dirs)
    md = _render_markdown(summary)
    target = out_dir or (run_dirs[0].parent if run_dirs else Path("."))
    _write_csv(summary["rows"], target / "summary.csv")
    print(md)


if __name__ == "__main__":
    main()
