"""Run entrypoint: config -> self-contained run directory -> score.

Usage: uv run python -m bombench.run <config.toml>
Assumes the game-side bridge is already listening (real mod or fake).
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from bombench.agents import DefuserAgent, ExpertAgent
from bombench.config import RunConfig
from bombench.events import EventLog
from bombench.game_client import GameClient
from bombench.orchestrator import Orchestrator
from bombench.prompts import DEFUSER_SYSTEM, EXPERT_SYSTEM
from bombench.providers import Provider, make_provider
from bombench.score import score_run, write_summary


def execute_run(
    config: RunConfig,
    config_path: Path,
    run_dir: Path,
    defuser_provider: Provider,
    expert_provider: Provider,
) -> dict:
    run_dir.mkdir(parents=True)
    shutil.copy(config_path, run_dir / "config.toml")
    log = EventLog(run_dir / "events.jsonl")
    game = GameClient(config.bridge_host, config.bridge_port, config.bridge_timeout)
    defuser = DefuserAgent(
        "defuser",
        defuser_provider,
        DEFUSER_SYSTEM,
        log,
        game,
        config.max_actions_per_round,
    )
    expert = ExpertAgent(
        "expert",
        expert_provider,
        EXPERT_SYSTEM,
        log,
        manual_pdf=config.expert.manual_pdf,
    )
    try:
        Orchestrator(game, defuser, expert, log, config).run()
    finally:
        transcripts = run_dir / "transcripts"
        transcripts.mkdir(exist_ok=True)
        for agent in (defuser, expert):
            (transcripts / f"{agent.name}.json").write_text(
                json.dumps(agent.history, indent=2), encoding="utf-8"
            )
        try:
            # A close failure propagates: per the spec, infrastructure
            # failures abort the run unscored rather than score a
            # possibly-truncated log.
            log.close()
        finally:
            game.close()
    result = score_run(run_dir)
    write_summary(run_dir, result)
    return result


def main() -> None:
    config_path = Path(sys.argv[1])
    config = RunConfig.from_toml(config_path)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
    # AI: the mission is now a raw DMG spec (e.g. "1*Wires time:5:00"); slug the
    # spec chars (* : whitespace) so they don't leak into the run-dir path.
    mission_slug = re.sub(r"[^A-Za-z0-9]+", "-", config.mission).strip("-")
    run_dir = (
        Path("runs")
        / f"{stamp}_{mission_slug}_{config.defuser.model.replace('/', '-')}"
    )
    result = execute_run(
        config,
        config_path,
        run_dir,
        make_provider(config.defuser.provider, config.defuser.model),
        make_provider(config.expert.provider, config.expert.model),
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
