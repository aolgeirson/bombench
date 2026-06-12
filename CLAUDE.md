# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

bombench is a benchmark harness for AI agents built on *Keep Talking and Nobody Explodes* (KTANE). Two LLM agents collaborate over a message channel: a **Defuser** that observes and operates the bomb through tools, and an **Expert** that holds the defusal manual (a PDF) but never sees the bomb. The benchmark measures communication and reasoning; scores are derived in post-processing from a complete event log.

Authoritative docs (read in this order when context is needed):
- `docs/superpowers/specs/2026-06-11-bombench-design.md` — the design decisions and invariants
- `docs/superpowers/plans/2026-06-11-bombench-harness.md` — the (completed) Python harness plan, including review amendments
- `docs/superpowers/research/2026-06-11-tp-ktane-recon.md` — verified facts about the Twitch Plays KTANE codebase for the not-yet-built C# mod

## Commands

```bash
uv sync                                  # install deps (Python >= 3.12)
uv run pytest                            # full suite (~50 tests, <1s, no network)
uv run pytest tests/test_defuser.py -v   # one file
uv run pytest tests/test_score.py::test_clean_defusal_scores_100 -v  # one test
uv run python -m bombench.run config.toml   # execute a benchmark run
uv run python -m bombench.score runs/<dir>  # re-score an existing run directory
```

A run needs a bridge listening on `bridge_host:bridge_port` (the C# mod, which does not exist yet — see "Continuing") and provider credentials: `OPENROUTER_API_KEY` and/or `ANTHROPIC_API_KEY`. Tests need neither: they use `tests/fake_bridge.py` and `tests/fake_provider.py`.

Pyright "Import could not be resolved" noise in editors means the editor isn't pointed at `.venv`; the suite is green under `uv run pytest`.

## Architecture

Three processes, two trust domains. The Python harness (this repo) talks newline-delimited JSON over TCP to a game-side bridge (future C# fork of Twitch Plays KTANE). All benchmark logic is in Python; the mod is intentionally dumb (serialize state, execute commands, pause/resume timer).

Flow of a run (`bombench/run.py` → `bombench/orchestrator.py`): rounds repeat [Expert's message → Defuser inner tool loop (`observe`/`act`/`send_message`/`end_session`) → Defuser's message → Expert reply] until defused, exploded, `end_session`, or caps. The bomb timer is paused except during `act` execution (turn-based by design).

Key structural facts that span multiple files:

- **Information asymmetry is enforced by the orchestrator**, not by prompts: `ExpertAgent.respond()` only ever receives the Defuser's message string. No code path passes observations, action results, or game events to the Expert. Preserve this when changing the orchestrator or agents.
- **The event log is the single source of truth** (`bombench/events.py`, JSONL per run). Scoring (`bombench/score.py`) is a pure function over it. If new behavior happens at runtime, it must be emitted as an event; the scorer's expected field names are produced by emit calls in `orchestrator.py` and `agents.py` — keep them in sync. `action_result` is the canonical strike source; `game_event` strike rows are informational.
- **Agents share a provider-neutral internal message format** documented at the top of `bombench/providers.py`; `to_openai_messages`/`to_anthropic_messages` convert it per provider (OpenRouter is the default route, Anthropic-direct the side route, chosen per agent in config). Two API-legality invariants are load-bearing: roles must alternate (hence `DefuserAgent._append_user_text` merges into a trailing user message), and every `tool_call` must get exactly one `tool_result` (hence "skipped: turn already ended" synthetic results for calls after a terminal tool call).
- **Infrastructure failures abort unscored.** Bridge protocol violations, socket loss, and log-close failures propagate out of `execute_run`; nothing catches them to score a partial log. Agent failures (invalid commands, hitting caps) ARE scored outcomes. Don't blur this line with new error handling.
- **The leakage rule:** observations (fake or real mod) may only contain what a human could see on the bomb — never solution state. `tests/fake_bridge.py` is the reference implementation and `test_module_observation_shows_wires_only` the pattern for guarding it.

### Wire contracts the future C# mod must honor

These are encoded in `tests/fake_bridge.py` and consumed across `game_client.py`, `agents.py`, `score.py`:

- Act result dict: `{"result": "success"|"strike"|"rejected", "strikes": int, "bomb": "active"|"defused"|"exploded", "reason"?: str}`
- Pushed event names: `module_solved`, `strike`, `bomb_defused`, `bomb_exploded`; pushed event lines are written **before** the response that triggered them
- Request/response framing: one JSON object per line; responses carry `id`/`ok`/`data`/`error`

## Continuing the project

Completed: the entire Python harness (plan above, all 13 tasks, merged to master). Not yet built, in rough order:

1. **The C# mod** (phase 2, needs its own design/plan): fork `github.com/samfundev/KtaneTwitchPlays` (MIT, active). The recon doc has the verified insertion point — replace the transport inside `Helpers/IRCConnection.cs` with a local TcpListener speaking the wire contract above, keeping `OnMessageReceived`/`SendMessage` signatures so all downstream solver code is untouched. Timer pause = `TimerComponent.SetRateModifier(0)` (public API). Edgework serialization can reuse `TwitchBomb.FillEdgework()`; per-module observation serializers (Wires, Button, Keypad for v1) must be written fresh, allowlist-tested against the leakage rule. Building the DLL needs a local KTANE install for game DLLs (net35; Linux/Mono works; don't touch GameObjects or you'll need the Unity 5.x editor).
2. **Oracle integration test** (spec'd, blocked on the mod): scripted agent reads the solution from the archived `ktane.log` and plays it through the real bridge — separates plumbing bugs from model ability. Run before any benchmark batch.
3. **`aborted` run path** (spec'd, unimplemented): on bridge crash/socket loss, emit `session_end{reason:"aborted"}` and exclude from aggregates. Deliberately deferred until a real bridge exists.
4. **Manual PDF asset**: the Expert needs the real KTANE defusal manual (bombmanual.com); config key `expert.manual_pdf`. Verify PDF input works through OpenRouter for target models (Anthropic-direct supports it natively; fallback is page images).
5. **Real-LLM smoke test** against the fake bridge (cheap OpenRouter model, Wires-only) to shake out provider plumbing before the mod lands.
6. **Batch aggregation** (`score.py` currently scores one run; spec calls for CSV/markdown summaries across runs/seeds) and LLM retry/backoff in providers — both deferred from the harness plan.

Scoring formula (interim headline, constants at the top of `score.py`): defused `100 − 10·strikes`; otherwise `(solved/total)·50 − 5·strikes`. The event log retains everything needed to redefine metrics without re-running bombs — that property is the point of the design; don't trade it away.
