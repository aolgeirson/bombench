import json

from bombench.aggregate import _leaderboard, _render_markdown, aggregate, main
from bombench.events import EventLog


def _write_run(run_dir, *, end, strikes, solved, total, mission="wires_v1",
               model=""):
    run_dir.mkdir(parents=True, exist_ok=True)
    if model:
        (run_dir / "config.toml").write_text(
            f'[run]\nmission = "{mission}"\n[defuser]\nmodel = "{model}"\n')
    log = EventLog(run_dir / "events.jsonl")
    log.emit("run_start", round=0, mission=mission, modules=total)
    for i in range(strikes):
        log.emit("action_result", round=1, result="strike",
                 strikes=i + 1, bomb="active")
    for i in range(solved):
        log.emit("game_event", round=1, event="module_solved", module_id=i + 1)
    log.emit("session_end", round=1, reason=end)
    log.close()
    return run_dir


def test_aggregate_mixed_runs(tmp_path):
    a = _write_run(tmp_path / "runs" / "a", end="defused", strikes=0,
                   solved=1, total=1)                       # score 100
    b = _write_run(tmp_path / "runs" / "b", end="exploded", strikes=0,
                   solved=1, total=2)                       # score 25
    c = _write_run(tmp_path / "runs" / "c", end="aborted", strikes=0,
                   solved=0, total=2)                       # score None

    summary = aggregate([a, b, c])

    assert [r["run"] for r in summary["rows"]] == ["a", "b"]
    assert summary["aborted_count"] == 1
    assert summary["defused_count"] == 1
    assert summary["exploded_count"] == 1
    assert summary["capped_count"] == 0
    assert summary["mean_score"] == (100 + 25) / 2
    assert summary["defusal_rate"] == 1 / 3
    assert summary["mean_strikes"] == 0
    assert summary["mean_solved_modules"] == 1


def test_aggregate_end_session_is_scored_not_aborted(tmp_path):
    # end_session is a legitimate scored outcome; it must appear in rows and in
    # its own bucket, never miscounted as aborted.
    a = _write_run(tmp_path / "runs" / "a", end="end_session", strikes=0,
                   solved=1, total=2)                       # score 25
    b = _write_run(tmp_path / "runs" / "b", end="aborted", strikes=0,
                   solved=0, total=1)                       # score None

    summary = aggregate([a, b])

    assert [r["run"] for r in summary["rows"]] == ["a"]
    assert summary["end_session_count"] == 1
    assert summary["aborted_count"] == 1
    assert summary["mean_score"] == 25


def test_aggregate_zero_runs():
    summary = aggregate([])
    assert summary["rows"] == []
    assert summary["defused_count"] == 0
    assert summary["mean_score"] is None


def test_leaderboard_groups_by_model_best_first(tmp_path):
    # model-A: one clean defusal (100); model-B: an exploded partial (25).
    a = _write_run(tmp_path / "a", end="defused", strikes=0, solved=1, total=1,
                   model="model-A")
    b = _write_run(tmp_path / "b", end="exploded", strikes=0, solved=1, total=2,
                   model="model-B")
    summary = aggregate([a, b])

    board = _leaderboard(summary["rows"])
    assert [g["model"] for g in board] == ["model-A", "model-B"]  # best first
    assert board[0]["defused"] == 1 and board[0]["mean_score"] == 100
    assert board[1]["defused"] == 0 and board[1]["mean_score"] == 25

    md = _render_markdown(summary)
    assert "## Per-model leaderboard" in md
    assert "model-A" in md and "model-B" in md


def test_single_model_has_no_leaderboard_section(tmp_path):
    a = _write_run(tmp_path / "a", end="defused", strikes=0, solved=1, total=1,
                   model="only")
    md = _render_markdown(aggregate([a]))
    assert "Per-model leaderboard" not in md


def test_aggregate_cli_writes_files(tmp_path, capsys):
    runs = tmp_path / "runs"
    _write_run(runs / "a", end="defused", strikes=0, solved=1, total=1)
    _write_run(runs / "b", end="aborted", strikes=0, solved=0, total=1)

    main([str(runs)])

    csv_path = runs / "summary.csv"
    md_out = capsys.readouterr().out
    assert csv_path.exists()
    lines = csv_path.read_text().splitlines()
    assert lines[0].split(",") == ["run", "timestamp", "mission", "model",
                                    "end", "strikes", "solved", "total", "score"]
    assert len(lines) == 2  # header + one non-aborted row
    assert "a" in lines[1]
    assert "| end |" in md_out
    assert "defused: 1" in md_out
    assert "aborted: 1" in md_out
