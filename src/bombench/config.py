"""Run configuration: one TOML file fully describes a run."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass
class AgentConfig:
    provider: str  # "openrouter" | "anthropic"
    model: str
    manual_pdf: Path | None = None


@dataclass
class RunConfig:
    mission: str
    max_rounds: int
    max_actions_per_round: int
    bridge_host: str
    bridge_port: int
    defuser: AgentConfig
    expert: AgentConfig
    bridge_timeout: float = 120.0  # seconds; a hung bridge read aborts the run

    @classmethod
    def from_toml(cls, path: Path) -> "RunConfig":
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        run, defuser, expert = raw["run"], raw["defuser"], raw["expert"]
        return cls(
            mission=run["mission"],
            max_rounds=run["max_rounds"],
            max_actions_per_round=run["max_actions_per_round"],
            bridge_host=run.get("bridge_host", "127.0.0.1"),
            bridge_port=run["bridge_port"],
            bridge_timeout=run.get("bridge_timeout", 120.0),
            defuser=AgentConfig(provider=defuser["provider"], model=defuser["model"]),
            expert=AgentConfig(
                provider=expert["provider"], model=expert["model"],
                manual_pdf=Path(expert["manual_pdf"]) if "manual_pdf" in expert else None,
            ),
        )
