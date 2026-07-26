"""Run a graded bomb suite against the live bridge and aggregate the results.

A suite is a set of per-mission config files (see ``configs/suite/``). Each is a
normal run config; an optional ``[suite]`` section carries the recommended
repetition count. This runner loops every config × reps against the live bridge,
writes one run dir per repetition, then aggregates them into CSV + markdown.

Usage:
  uv run python -m bombench.suite configs/suite [--reps N] [--out DIR] \\
      [--defuser-model M] [--expert-model M]

- A directory argument expands to its ``*.toml`` files (sorted); files may also
  be passed directly.
- ``--reps`` overrides every config's ``[suite].reps`` (handy for a 1-rep smoke
  pass of the whole suite).
- ``--defuser-model`` / ``--expert-model`` override the model in every config
  (so "run the suite for model X" is one command); the effective config is
  recorded in each run dir.

A single bomb failing (bridge hiccup, connection loss) is logged and skipped so
one bad run can't kill the batch; aborted runs are excluded from the aggregates.
"""
from __future__ import annotations

import argparse
import re
import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from bombench.aggregate import _render_markdown, _write_csv, aggregate
from bombench.config import RunConfig
from bombench.errors import InfrastructureError
from bombench.providers import Provider, make_provider
from bombench.run import execute_run

DEFAULT_REPS = 5


@dataclass(frozen=True)
class ModelPairing:
    """One (defuser, expert) model assignment to run the whole suite under.

    ``None`` means "keep each config's own model" — the single default pairing
    when neither ``--models`` nor a per-role override is given.
    """
    defuser: str | None
    expert: str | None

    @property
    def slug(self) -> str:
        # AI: names the per-pairing run subdir. Same model in both roles -> one
        # slug; independent pair -> "defuser__expert". Slug the model id chars
        # (/, :, etc.) the same way run.py slugs mission specs.
        def s(m: str | None) -> str:
            return re.sub(r"[^A-Za-z0-9]+", "-", m or "default").strip("-")
        if self.defuser == self.expert:
            return s(self.defuser)
        return f"{s(self.defuser)}__{s(self.expert)}"


def _parse_pairings(
    models: str | None, defuser_model: str | None, expert_model: str | None,
) -> list[ModelPairing]:
    """Turn the CLI model args into an ordered list of pairings to run.

    Without ``--models`` this is a single pairing carrying the (possibly None)
    per-role overrides — i.e. the pre-existing single-batch behavior. With
    ``--models`` each comma-separated token is one pairing: ``X`` uses X in both
    roles; ``D|E`` pairs defuser D with expert E (``|`` is safe — model ids use
    ``/`` and ``:`` but never ``|``).
    """
    if not models:
        return [ModelPairing(defuser_model, expert_model)]
    pairings: list[ModelPairing] = []
    for token in models.split(","):
        token = token.strip()
        if not token:
            continue
        if "|" in token:
            d, e = (part.strip() for part in token.split("|", 1))
        else:
            d = e = token
        pairings.append(ModelPairing(d, e))
    return pairings


def _default_provider_factory(role: str, provider: str, model: str) -> Provider:
    return make_provider(provider, model)


def _render_config(raw: dict, *, defuser_model: str | None,
                   expert_model: str | None) -> str:
    """Render an effective run config (with model overrides) back to TOML text.

    Written into each run dir so the recorded config matches what actually ran.
    """
    run, defuser, expert = raw["run"], raw["defuser"], raw["expert"]
    d_model = defuser_model or defuser["model"]
    e_model = expert_model or expert["model"]
    lines = [
        "[run]",
        f'mission = "{run["mission"]}"',
        f'max_rounds = {run["max_rounds"]}',
        f'max_actions_per_round = {run["max_actions_per_round"]}',
        f'bridge_host = "{run.get("bridge_host", "127.0.0.1")}"',
        f'bridge_port = {run["bridge_port"]}',
        "",
        "[defuser]",
        f'provider = "{defuser["provider"]}"',
        f'model = "{d_model}"',
        "",
        "[expert]",
        f'provider = "{expert["provider"]}"',
        f'model = "{e_model}"',
    ]
    if "manual_pdf" in expert:
        lines.append(f'manual_pdf = "{expert["manual_pdf"]}"')
    return "\n".join(lines) + "\n"


def _collect_config_files(args: list[str]) -> list[Path]:
    files: list[Path] = []
    for arg in args:
        p = Path(arg)
        if p.is_dir():
            files.extend(sorted(p.glob("*.toml")))
        else:
            files.append(p)
    return files


def _run_batch(
    config_files: list[Path],
    batch_dir: Path,
    *,
    reps: int | None,
    defuser_model: str | None,
    expert_model: str | None,
    provider_factory,
    label_prefix: str = "",
) -> list[Path]:
    """Run every config × reps into batch_dir. Returns the completed run dirs."""
    batch_dir.mkdir(parents=True, exist_ok=True)
    configs_dir = batch_dir / "_configs"
    configs_dir.mkdir(exist_ok=True)

    run_dirs: list[Path] = []
    for cfg_file in config_files:
        raw = tomllib.loads(cfg_file.read_text(encoding="utf-8"))
        n = reps if reps is not None else raw.get("suite", {}).get("reps", DEFAULT_REPS)
        toml_text = _render_config(raw, defuser_model=defuser_model,
                                   expert_model=expert_model)
        for i in range(1, n + 1):
            label = f"{cfg_file.stem}_r{i:02d}"
            eff_path = configs_dir / f"{label}.toml"
            eff_path.write_text(toml_text, encoding="utf-8")
            config = RunConfig.from_toml(eff_path)
            run_dir = batch_dir / label
            print(f"[suite] {label_prefix}{label}: mission={config.mission!r} ...", flush=True)
            try:
                result = execute_run(
                    config, eff_path, run_dir,
                    provider_factory("defuser", config.defuser.provider, config.defuser.model),
                    provider_factory("expert", config.expert.provider, config.expert.model),
                )
            except (InfrastructureError, OSError) as e:
                # One bad bomb (bridge loss, refused connection) must not kill the
                # batch. Skip it; it simply won't appear in the aggregates.
                print(f"[suite] {label_prefix}{label}: SKIPPED "
                      f"({type(e).__name__}: {e})", flush=True)
                continue
            run_dirs.append(run_dir)
            print(f"[suite] {label_prefix}{label}: end={result['end']} "
                  f"score={result['score']}", flush=True)
    return run_dirs


def run_suite(
    config_files: list[Path],
    out_dir: Path,
    *,
    reps: int | None = None,
    defuser_model: str | None = None,
    expert_model: str | None = None,
    models: str | None = None,
    provider_factory=_default_provider_factory,
) -> dict:
    """Run every config × reps for each model pairing, then aggregate.

    Without ``models`` this runs a single pairing straight into out_dir (the
    original behavior). With ``models`` each pairing gets its own
    ``out_dir/<pairing-slug>/`` subdir; the returned summary aggregates the
    union across every pairing (and carries a per-model leaderboard).
    """
    pairings = _parse_pairings(models, defuser_model, expert_model)
    out_dir.mkdir(parents=True, exist_ok=True)

    run_dirs: list[Path] = []
    for pairing in pairings:
        # AI: only namespace by model when actually sweeping models; the single
        # default pairing writes straight into out_dir (preserves run-dir paths).
        batch_dir = out_dir / pairing.slug if models else out_dir
        label_prefix = f"{pairing.slug}/" if models else ""
        run_dirs.extend(_run_batch(
            config_files, batch_dir,
            reps=reps, defuser_model=pairing.defuser, expert_model=pairing.expert,
            provider_factory=provider_factory, label_prefix=label_prefix,
        ))

    summary = aggregate(run_dirs)
    _write_csv(summary["rows"], out_dir / "summary.csv")
    (out_dir / "summary.md").write_text(_render_markdown(summary), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a bomb suite against the live bridge.")
    parser.add_argument("configs", nargs="+", help="config dir(s) and/or .toml file(s)")
    parser.add_argument("--reps", type=int, default=None,
                        help="override every config's [suite].reps")
    parser.add_argument("--out", type=Path, default=None, help="output dir (default runs/suite-<ts>)")
    parser.add_argument("--defuser-model", default=None)
    parser.add_argument("--expert-model", default=None)
    parser.add_argument("--models", default=None,
                        help="comma-separated model pairings to sweep; token 'X' "
                             "uses X in both roles, 'D|E' pairs defuser D with "
                             "expert E. Each pairing gets its own out_dir subdir.")
    args = parser.parse_args()

    config_files = _collect_config_files(args.configs)
    if not config_files:
        parser.error("no config files found")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
    out_dir = args.out or Path("runs") / f"suite-{stamp}"

    summary = run_suite(
        config_files, out_dir,
        reps=args.reps, defuser_model=args.defuser_model,
        expert_model=args.expert_model, models=args.models,
    )
    print(_render_markdown(summary))
    print(f"\n[suite] wrote {out_dir}/summary.csv and summary.md")


if __name__ == "__main__":
    main()
