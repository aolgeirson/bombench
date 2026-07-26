# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

bombench is a benchmark harness for AI agents built on *Keep Talking and Nobody Explodes* (KTANE). Two LLM agents collaborate over a message channel: a **Defuser** that observes and operates the bomb through tools, and an **Expert** that holds the defusal manual (a PDF) but never sees the bomb. The benchmark measures communication and reasoning; scores are derived in post-processing from a complete event log.

Authoritative docs (read in this order when context is needed):
- `docs/superpowers/specs/2026-06-11-bombench-design.md` — the design decisions and invariants
- `docs/superpowers/plans/2026-06-11-bombench-harness.md` — the (completed) Python harness plan, including review amendments
- `docs/superpowers/research/2026-06-11-tp-ktane-recon.md` — verified facts about the Twitch Plays KTANE codebase for the C# mod (now built; superseded on specifics by the in-tree source under `KtaneTwitchPlays/`)

## Commands

```bash
uv sync                                  # install deps (Python >= 3.12)
uv run pytest                            # full suite (~50 tests, <1s, no network)
uv run pytest tests/test_defuser.py -v   # one file
uv run pytest tests/test_score.py::test_clean_defusal_scores_100 -v  # one test
uv run python -m bombench.run config.toml   # execute a single benchmark run
uv run python -m bombench.score runs/<dir>  # re-score an existing run directory
uv run python -m bombench.suite configs/suite --reps 1   # run the eval suite (× reps) + aggregate
uv run python -m bombench.aggregate runs/<suite-dir>     # re-aggregate runs -> CSV + markdown
```

A run needs a bridge listening on `bridge_host:bridge_port` (the C# mod, which does not exist yet — see "Continuing") and provider credentials: `OPENROUTER_API_KEY` and/or `ANTHROPIC_API_KEY`. Tests need neither: they use `tests/fake_bridge.py` and `tests/fake_provider.py`.

Pyright "Import could not be resolved" noise in editors means the editor isn't pointed at `.venv`; the suite is green under `uv run pytest`.

## Architecture

Three processes, two trust domains. The Python harness (this repo) talks newline-delimited JSON over TCP to a game-side bridge (C# fork of Twitch Plays KTANE, now built in `KtaneTwitchPlays/`). All benchmark logic is in Python; the mod is intentionally dumb (serialize state, execute commands, pause/resume timer).

Flow of a run (`bombench/run.py` → `bombench/orchestrator.py`): rounds repeat [Expert's message → Defuser inner tool loop (`observe`/`act`/`send_message`/`end_session`) → Defuser's message → Expert reply] until defused, exploded, `end_session`, or caps. The bomb timer is paused except during `act` execution (turn-based by design).

Key structural facts that span multiple files:

- **Information asymmetry is enforced by the orchestrator**, not by prompts: `ExpertAgent.respond()` only ever receives the Defuser's message string. No code path passes observations, action results, or game events to the Expert. Preserve this when changing the orchestrator or agents.
- **The event log is the single source of truth** (`bombench/events.py`, JSONL per run). Scoring (`bombench/score.py`) is a pure function over it. If new behavior happens at runtime, it must be emitted as an event; the scorer's expected field names are produced by emit calls in `orchestrator.py` and `agents.py` — keep them in sync. `action_result` is the canonical strike source; `game_event` strike rows are informational.
- **Agents share a provider-neutral internal message format** documented at the top of `bombench/providers.py`; `to_openai_messages`/`to_anthropic_messages` convert it per provider (OpenRouter is the default route, Anthropic-direct the side route, chosen per agent in config). Two API-legality invariants are load-bearing: roles must alternate (hence `DefuserAgent._append_user_text` merges into a trailing user message), and every `tool_call` must get exactly one `tool_result` (hence "skipped: turn already ended" synthetic results for calls after a terminal tool call).
- **Infrastructure failures abort unscored.** Bridge protocol violations, socket loss, and log-close failures propagate out of `execute_run`; nothing catches them to score a partial log. Agent failures (invalid commands, hitting caps) ARE scored outcomes. Don't blur this line with new error handling.
- **The leakage rule:** observations (fake or real mod) may only contain what a human could see on the bomb — never solution state. `tests/fake_bridge.py` is the reference implementation; `tests/test_leakage.py` guards it with exact-allowlist fixtures (Python side), mirrored by `BridgeCore.Tests/SerializerTests.cs` (C# side) — keep the two allowlists identical.

### Wire contracts the C# mod honors

These are encoded in `tests/fake_bridge.py` and consumed across `game_client.py`, `agents.py`, `score.py`:

- Act result dict: `{"result": "success"|"strike"|"rejected", "strikes": int, "bomb": "active"|"defused"|"exploded", "reason"?: str}`
- Pushed event names: `module_solved`, `strike`, `bomb_defused`, `bomb_exploded`; pushed event lines are written **before** the response that triggered them
- Request/response framing: one JSON object per line; responses carry `id`/`ok`/`data`/`error`

## Continuing the project

**Phase 1 — Python harness:** complete, merged to master. Includes the mod-support additions: `GameClient.start_mission`, a multi-module `tests/fake_bridge.py` (Wires/Button/Keypad from a mission spec), Button/Keypad/bomb leakage fixtures (`tests/test_leakage.py`), and the no-LLM `tests/scripted_player.py`.

**Phase 2 — the C# bridge mod:** BUILT, in the nested repo `KtaneTwitchPlays/` (fork of `github.com/samfundev/KtaneTwitchPlays`, MIT — its own git, untracked by this repo). Spec `docs/superpowers/specs/2026-06-23-bombench-csharp-mod-design.md`, plan `docs/superpowers/plans/2026-06-23-bombench-csharp-mod.md`. Architecture: a **Unity-free POCO core** (`TwitchPlaysAssembly/Src/Bridge/Core/`, NUnit-tested via `BridgeCore.Tests/`) behind an `IBombView` seam, plus a thin **Unity adapter** (`Bridge/Unity/`); transport swapped inside `Helpers/IRCConnection.cs` (IRC/SSL → localhost TcpListener on `127.0.0.1:8765`).
   - **Part B (POCO core):** done, on `KtaneTwitchPlays` master. `dotnet test BridgeCore.Tests` → 21 green.
   - **Part C (Unity adapter):** done, on `KtaneTwitchPlays` master. Builds **headlessly via mono/msbuild — no Unity editor needed** (KTANE is installed locally; game DLLs resolve via the `GameFolder` msbuild property).
   - **Part D (live in-game validation): DONE (2026-07-21).** Verified end-to-end against the real game: a bridge `start_mission("1*Wires")` launches via DMG, is solved, and the final `act` emits `success` + `module_solved` + `bomb_defused` (also `"3*Wires"`); `tests/test_live_bridge.py` DMG tests green under `BOMBENCH_LIVE_BRIDGE=1`. The four earlier fixes (`84fb6614`) + four live-DMG bring-up fixes are on **`bridge-partD-fix-live`** (`58166985`), not yet merged to master (reconciliation pending). **Full detail + reconciliation: `docs/bridge-mod/HANDOFF.md`.**

**Still open** (rough order; living checklist in `TODO.md`): reconcile the C# branch (merge `bridge-partD-fix-live` → master, prune the stale worktree, restore the stash — see HANDOFF); a real Defuser/Expert run end-to-end against the live bridge; verify OpenRouter PDF input for the **manual PDF asset** (`assets/manual.pdf`, present); a **real-LLM smoke test**; widen the live suite beyond Wires. **Done:** Part D + DMG launch, the `aborted` run path, DMG wiring in the run flow, batch aggregation, LLM retry/backoff.

**Caveat that broke a design assumption:** the plan to have the scripted-player "read the solution from `ktane.log`" does NOT hold for vanilla modules — KTANE's `Player.log` logs structure but not the answer. Use deterministic solvers (a Wires solver is in the handoff doc) or DMG seeded/known missions instead.

Scoring formula (interim headline, constants at the top of `score.py`): defused `100 − 10·strikes`; otherwise `(solved/total)·50 − 5·strikes`. The event log retains everything needed to redefine metrics without re-running bombs — that property is the point of the design; don't trade it away.
