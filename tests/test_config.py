from pathlib import Path

from bombench.config import RunConfig

SAMPLE = """\
[run]
mission = "wires_v1"
max_rounds = 20
max_actions_per_round = 10
bridge_port = 8765

[defuser]
provider = "openrouter"
model = "deepseek/deepseek-chat"

[expert]
provider = "anthropic"
model = "claude-haiku-4"
manual_pdf = "assets/manual.pdf"
"""


def test_from_toml_parses_all_sections(tmp_path):
    path = tmp_path / "run.toml"
    path.write_text(SAMPLE)
    cfg = RunConfig.from_toml(path)
    assert cfg.mission == "wires_v1"
    assert cfg.max_rounds == 20 and cfg.max_actions_per_round == 10
    assert cfg.bridge_host == "127.0.0.1"  # default
    assert cfg.bridge_port == 8765
    assert cfg.bridge_timeout == 120.0  # default
    assert cfg.defuser.provider == "openrouter" and cfg.defuser.manual_pdf is None
    assert cfg.expert.model == "claude-haiku-4"
    assert cfg.expert.manual_pdf == Path("assets/manual.pdf")
