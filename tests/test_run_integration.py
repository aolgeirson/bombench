import json

from bombench.config import RunConfig
from bombench.events import EventLog
from bombench.providers import Completion, ToolCall
from bombench.run import execute_run
from tests.fake_bridge import FakeBridgeServer
from tests.fake_provider import FakeProvider

CONFIG_TEMPLATE = """\
[run]
mission = "wires_v1"
max_rounds = 10
max_actions_per_round = 10
bridge_port = {port}

[defuser]
provider = "openrouter"
model = "test-defuser"

[expert]
provider = "anthropic"
model = "test-expert"
"""


def test_full_run_produces_artifacts_and_score(tmp_path):
    server = FakeBridgeServer()
    config_path = tmp_path / "run.toml"
    config_path.write_text(CONFIG_TEMPLATE.format(port=server.port))
    config = RunConfig.from_toml(config_path)
    run_dir = tmp_path / "runs" / "test-run"

    defuser = FakeProvider([
        Completion(tool_calls=[ToolCall("c1", "observe", {})]),
        Completion(tool_calls=[ToolCall("c2", "send_message",
                                        {"text": "4 wires: red blue yellow blue"})]),
        Completion(tool_calls=[ToolCall("c3", "act", {"module_id": 1, "command": "cut 3"})]),
    ])
    expert = FakeProvider([Completion(text="Cut the third wire.")])

    result = execute_run(config, config_path, run_dir, defuser, expert)
    server.close()

    assert result["score"] == 100 and result["end"] == "defused"
    assert (run_dir / "config.toml").read_text() == config_path.read_text()
    types = [e.type for e in EventLog.read(run_dir / "events.jsonl")]
    assert "run_start" in types and "session_end" in types
    for name in ("defuser", "expert"):
        history = json.loads((run_dir / "transcripts" / f"{name}.json").read_text())
        assert isinstance(history, list) and history
        assert all("role" in m and "content" in m for m in history)
