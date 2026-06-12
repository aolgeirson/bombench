from bombench.events import EventLog


def test_emit_then_read_round_trips(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")
    log.emit("action", round=1, module_id=2, command="cut 3")
    log.emit("session_end", round=1, reason="defused")
    log.close()

    events = EventLog.read(tmp_path / "events.jsonl")
    assert [e.type for e in events] == ["action", "session_end"]
    assert events[0].round == 1
    assert events[0].data == {"module_id": 2, "command": "cut 3"}
    assert events[0].ts  # timestamp present


def test_appends_do_not_clobber(tmp_path):
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    log.emit("run_start", round=0, modules=1)
    log.close()
    log2 = EventLog(path)
    log2.emit("session_end", round=1, reason="capped")
    log2.close()
    assert len(EventLog.read(path)) == 2


def test_read_skips_blank_lines(tmp_path):
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    log.emit("run_start", round=0, modules=1)
    log.close()
    path.write_text(path.read_text() + "\n\n")
    assert len(EventLog.read(path)) == 1
