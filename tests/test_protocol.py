import json

from bombench.protocol import GameEvent, Request, Response, parse_line


def test_request_serializes_to_json_line():
    req = Request(id=7, type="act", params={"module_id": 2, "command": "cut 3"})
    assert json.loads(req.to_line()) == {"id": 7, "type": "act", "module_id": 2, "command": "cut 3"}
    assert req.to_line().endswith(b"\n")


def test_parse_line_response():
    resp = parse_line(b'{"id": 7, "ok": true, "data": {"result": "success"}}')
    assert isinstance(resp, Response)
    assert resp.id == 7 and resp.ok and resp.data["result"] == "success" and resp.error is None


def test_parse_line_error_response():
    resp = parse_line(b'{"id": 8, "ok": false, "error": "no module 9"}')
    assert isinstance(resp, Response)
    assert not resp.ok and resp.error == "no module 9" and resp.data == {}


def test_parse_line_event():
    ev = parse_line(b'{"event": "strike", "module_id": 2, "strikes": 1}')
    assert isinstance(ev, GameEvent)
    assert ev.event == "strike" and ev.data == {"module_id": 2, "strikes": 1}
