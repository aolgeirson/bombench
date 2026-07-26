from bombench.providers import Completion, ToolCall
from bombench.suite import (
    ModelPairing,
    _parse_pairings,
    _render_config,
    run_suite,
)
from tests.fake_bridge import FakeBridgeServer
from tests.fake_provider import FakeProvider


def _mini_config(port, mission="1*Wires"):
    return (f'[run]\nmission = "{mission}"\nmax_rounds = 6\n'
            f'max_actions_per_round = 8\nbridge_port = {port}\n'
            '[defuser]\nprovider = "openrouter"\nmodel = "base"\n'
            '[expert]\nprovider = "openrouter"\nmodel = "base"\n')


def _defusing_factory(role, provider, model):
    if role == "defuser":
        return FakeProvider([
            Completion(tool_calls=[ToolCall("c1", "observe", {})]),
            Completion(tool_calls=[ToolCall("c2", "send_message", {"text": "4 wires"})]),
            Completion(tool_calls=[ToolCall("c3", "act", {"module_id": 1, "command": "cut 3"})]),
        ])
    return FakeProvider([Completion(text="cut the third wire")])


def test_run_suite_loops_configs_and_aggregates(tmp_path):
    # One fake bridge per config (the fake double serves a single connection).
    s1, s2 = FakeBridgeServer("1*Wires"), FakeBridgeServer("1*Wires")
    cfg_dir = tmp_path / "configs"
    cfg_dir.mkdir()
    (cfg_dir / "a.toml").write_text(_mini_config(s1.port))
    (cfg_dir / "b.toml").write_text(_mini_config(s2.port))

    out = tmp_path / "out"
    try:
        summary = run_suite(sorted(cfg_dir.glob("*.toml")), out, reps=1,
                            provider_factory=_defusing_factory)
    finally:
        s1.close()
        s2.close()

    # Both runs defused; summary + artifacts written.
    assert summary["defused_count"] == 2
    assert len(summary["rows"]) == 2
    assert (out / "summary.csv").exists() and (out / "summary.md").exists()
    for label in ("a_r01", "b_r01"):
        assert (out / label / "events.jsonl").exists()
        assert (out / label / "config.toml").exists()  # effective config recorded


def test_parse_pairings_default_and_sweep():
    # No --models: one pairing carrying the (possibly None) per-role overrides.
    assert _parse_pairings(None, None, None) == [ModelPairing(None, None)]
    assert _parse_pairings(None, "d", "e") == [ModelPairing("d", "e")]
    # --models: 'X' -> both roles; 'D|E' -> independent pair; commas separate.
    assert _parse_pairings("openai/gpt-4o-mini, anthropic/x|openai/y", None, None) == [
        ModelPairing("openai/gpt-4o-mini", "openai/gpt-4o-mini"),
        ModelPairing("anthropic/x", "openai/y"),
    ]


def test_pairing_slug():
    assert ModelPairing("openai/gpt-4o-mini", "openai/gpt-4o-mini").slug == "openai-gpt-4o-mini"
    assert ModelPairing("anthropic/x", "openai/y").slug == "anthropic-x__openai-y"


def test_run_suite_models_namespaces_by_pairing(tmp_path):
    # A single (truthy) model pairing must land under out/<slug>/ and still
    # write the combined summary at the top level.
    s1, s2 = FakeBridgeServer("1*Wires"), FakeBridgeServer("1*Wires")
    cfg_dir = tmp_path / "configs"
    cfg_dir.mkdir()
    (cfg_dir / "a.toml").write_text(_mini_config(s1.port))
    (cfg_dir / "b.toml").write_text(_mini_config(s2.port))

    out = tmp_path / "out"
    try:
        summary = run_suite(sorted(cfg_dir.glob("*.toml")), out, reps=1,
                            models="my/model", provider_factory=_defusing_factory)
    finally:
        s1.close()
        s2.close()

    assert summary["defused_count"] == 2
    assert (out / "summary.csv").exists() and (out / "summary.md").exists()
    for label in ("a_r01", "b_r01"):
        assert (out / "my-model" / label / "events.jsonl").exists()
    # the recorded (overridden) model is what the sweep asked for
    assert all(r["model"] == "my/model" for r in summary["rows"])


def test_render_config_applies_model_overrides():
    raw = {
        "run": {"mission": "1*Wires", "max_rounds": 20, "max_actions_per_round": 10,
                "bridge_port": 8765},
        "defuser": {"provider": "openrouter", "model": "base"},
        "expert": {"provider": "openrouter", "model": "base", "manual_pdf": "assets/manual.pdf"},
    }
    text = _render_config(raw, defuser_model="x/defuser", expert_model="x/expert")
    assert 'model = "x/defuser"' in text
    assert 'model = "x/expert"' in text
    assert 'manual_pdf = "assets/manual.pdf"' in text
    # no override -> keep the config's own model
    text2 = _render_config(raw, defuser_model=None, expert_model=None)
    assert text2.count('model = "base"') == 2
