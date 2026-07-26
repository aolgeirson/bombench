import json

from bombench.events import EventLog
from bombench.score import score_run, write_summary


def write_fixture(tmp_path, *, end, strikes, solved, total=1):
    log = EventLog(tmp_path / "events.jsonl")
    log.emit("run_start", round=0, mission="wires_v1", modules=total)
    for i in range(strikes):
        log.emit("action_result", round=1, result="strike", strikes=i + 1, bomb="active")
    for i in range(solved):
        log.emit("game_event", round=1, event="module_solved", module_id=i + 1)
    log.emit("session_end", round=1, reason=end)
    log.close()
    return tmp_path


def test_clean_defusal_scores_100(tmp_path):
    run_dir = write_fixture(tmp_path, end="defused", strikes=0, solved=1)
    result = score_run(run_dir)
    assert result["score"] == 100
    assert result["end"] == "defused"
    assert result["strikes"] == 0
    assert result["solved_modules"] == 1
    assert result["total_modules"] == 1


def test_defusal_with_strikes_penalized(tmp_path):
    run_dir = write_fixture(tmp_path, end="defused", strikes=2, solved=1)
    assert score_run(run_dir)["score"] == 80


def test_explosion_partial_credit(tmp_path):
    run_dir = write_fixture(tmp_path, end="exploded", strikes=3, solved=1, total=2)
    # 1/2 * 50 - 5*3 = 10
    assert score_run(run_dir)["score"] == 10


def test_capped_run_no_progress(tmp_path):
    run_dir = write_fixture(tmp_path, end="capped", strikes=1, solved=0, total=2)
    assert score_run(run_dir)["score"] == -5


def test_any_defusal_beats_any_failure(tmp_path):
    # Worst defusal (3 strikes... impossible in-game, but formula-wise: 70)
    # still beats best failure (all-but-defused: 50).
    (tmp_path / "a").mkdir()
    defused = write_fixture(tmp_path / "a", end="defused", strikes=2, solved=1)
    (tmp_path / "b").mkdir()
    failed = write_fixture(tmp_path / "b", end="capped", strikes=0, solved=2, total=2)
    assert score_run(defused)["score"] > score_run(failed)["score"]


def test_summary_aggregates_tokens_and_cost(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")
    log.emit("run_start", round=0, mission="1*Wires", modules=1)
    log.emit("llm_call", round=1, agent="defuser",
             usage={"input_tokens": 100, "output_tokens": 20, "cost": 0.001})
    log.emit("llm_call", round=1, agent="expert",
             usage={"input_tokens": 5000, "output_tokens": 50, "cost": 0.01})
    # AI: a null-usage call (see providers._usage) must not break aggregation.
    log.emit("llm_call", round=2, agent="defuser",
             usage={"input_tokens": 0, "output_tokens": 0})
    log.emit("game_event", round=2, event="module_solved", module_id=1)
    log.emit("session_end", round=2, reason="defused")
    log.close()

    result = score_run(tmp_path)
    assert result["input_tokens"] == 5100
    assert result["output_tokens"] == 70
    assert result["cost"] == 0.011
    assert result["llm_calls"] == 3
    assert result["rounds"] == 2
    assert result["mission"] == "1*Wires"
    assert result["by_agent"]["expert"] == {
        "input_tokens": 5000, "output_tokens": 50, "cost": 0.01, "calls": 1}
    assert result["by_agent"]["defuser"]["calls"] == 2


def test_write_summary_persists_json(tmp_path):
    run_dir = write_fixture(tmp_path, end="defused", strikes=0, solved=1)
    result = score_run(run_dir)
    write_summary(run_dir, result)
    written = json.loads((run_dir / "summary.json").read_text())
    assert written == result


def test_aborted_returns_null_score(tmp_path):
    run_dir = write_fixture(tmp_path, end="aborted", strikes=1, solved=0, total=2)
    result = score_run(run_dir)
    assert result["end"] == "aborted"
    assert result["score"] is None
    assert result["strikes"] == 1
    assert result["solved_modules"] == 0
    assert result["total_modules"] == 2
