"""Real-LLM smoke test for the full execute_run loop (skipped by default).

Gated on ``BOMBENCH_LIVE_LLM=1`` (distinct from ``BOMBENCH_LIVE_BRIDGE``) and
``BOMBENCH_SMOKE_MODEL``. Runs one full end-to-end ``execute_run`` against the
in-process ``FakeBridgeServer`` with a real OpenRouter model — no game, no
Unity, no real bridge. This validates provider plumbing + the full orchestrator
loop with a real model.

It does NOT assert the LLM defuses: that is the benchmark, not plumbing. It
only asserts the loop completes without infrastructure failure and produces
valid scored artifacts.

``BOMBENCH_LIVE_BRIDGE`` is intentionally ignored here: this scaffold always
uses the fake bridge. The real-bridge mode (B4) is a later step.

If ``assets/manual.pdf`` is present, it is attached to the Expert config
(validating OpenRouter PDF acceptance as a side effect); otherwise the manual
is left unset and the test still validates plumbing.

This test may take a couple of minutes when run for real (real LLM calls).
``pytest-timeout`` is not a dependency, so no per-test timeout is enforced.
"""
import os
from pathlib import Path

import pytest

from bombench.config import RunConfig
from bombench.events import EventLog
from bombench.providers import OpenRouterProvider
from bombench.run import execute_run
from tests.fake_bridge import FakeBridgeServer

CONFIG_TEMPLATE = """\
[run]
mission = "wires_v1"
max_rounds = 6
max_actions_per_round = 8
bridge_port = {port}

[defuser]
provider = "openrouter"
model = "{model}"

[expert]
provider = "openrouter"
model = "{model}"
"""

PDF_PATH = Path("assets/manual.pdf")


@pytest.mark.skipif(
    os.environ.get("BOMBENCH_LIVE_LLM") != "1",
    reason="set BOMBENCH_LIVE_LLM=1 to run the real-LLM smoke test",
)
@pytest.mark.skipif(
    not os.environ.get("BOMBENCH_SMOKE_MODEL"),
    reason="set BOMBENCH_SMOKE_MODEL=<openrouter model id> to pick the model",
)
def test_smoke_live_llm_end_to_end(tmp_path):
    """One full execute_run against the fake bridge with a real OpenRouter model."""
    model = os.environ["BOMBENCH_SMOKE_MODEL"]

    server = FakeBridgeServer("1*Wires")
    config_path = tmp_path / "run.toml"
    config_path.write_text(CONFIG_TEMPLATE.format(port=server.port, model=model))
    config = RunConfig.from_toml(config_path)
    if PDF_PATH.exists():
        config.expert.manual_pdf = PDF_PATH

    run_dir = tmp_path / "runs" / "smoke"
    defuser_provider = OpenRouterProvider(model=model)
    expert_provider = OpenRouterProvider(model=model)

    try:
        result = execute_run(
            config, config_path, run_dir, defuser_provider, expert_provider
        )
    finally:
        server.close()

    # 1. No exception (implicit): provider plumbing + full loop work end-to-end.
    # 2. Artifacts exist.
    assert (run_dir / "events.jsonl").exists()
    assert (run_dir / "transcripts" / "defuser.json").exists()
    assert (run_dir / "transcripts" / "expert.json").exists()
    # 3. A scored outcome, not an infrastructure abort.
    assert result["end"] in ("defused", "exploded", "capped", "end_session")
    # 4. A real numeric score.
    assert result["score"] is not None
    # 5. The event log bookends the run.
    types = [e.type for e in EventLog.read(run_dir / "events.jsonl")]
    assert "run_start" in types and "session_end" in types
