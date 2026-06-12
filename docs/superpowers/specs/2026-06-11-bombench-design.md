# Bombench — Design

A benchmark harness for AI agents built on *Keep Talking and Nobody Explodes* (KTANE), assessing communication, problem solving, and general reasoning. Two LLM agents — a **Defuser** who plays the game and an **Expert** who holds the manual — collaborate over a shared message channel while keeping private reasoning.

Supersedes `plan_v0.md` (kept as the original sketch).

## Decisions

| Question | Decision |
|---|---|
| Game interface | Real game + mod API: fork Twitch Plays KTANE (TP), replace Twitch/IRC with a local TCP/JSON bridge |
| Module scope (v1) | Starter subset: Wires, The Button, Keypad; expand later |
| Timer | Paused while agents think; runs only during action execution (turn-based) |
| Scoring | Log everything; metrics derived in post-processing; composite game score as interim headline |
| Expert's manual | The real bomb-defusal manual PDF, as-is |
| Model providers | OpenRouter (OpenAI-compatible API) as default; native Anthropic SDK side route; configurable per agent |
| Navigation | Abstracted away: modules addressed by ID, the mod handles focus/camera (as TP does); edgework reported directly in bomb-level observations |

## Architecture

Three processes, two trust domains:

```
┌─────────────────────────── Harness (Python) ───────────────────────────┐
│                                                                        │
│  Orchestrator ── run config, turn loop, caps, structured logging       │
│      │                                                                 │
│      ├── Defuser Agent ←─ shared channel ─→ Expert Agent               │
│      │   (LLM via OpenRouter             (LLM + manual PDF,            │
│      │    or Anthropic direct)            same provider options)       │
│      │                                                                 │
│      └── Game Client ── TCP/JSON ──┐                                   │
└────────────────────────────────────┼───────────────────────────────────┘
                                     │
                  ┌──────────────────┴──────────────────┐
                  │  KTANE + forked TP mod (C#/Unity)   │
                  │  bridge server · observation        │
                  │  serializers · timer pause control  │
                  └─────────────────────────────────────┘
```

Principles:

- **The mod is dumb, the harness is smart.** The mod only serializes state, executes TP-syntax commands, and pauses/resumes the timer. All benchmark logic lives in Python, keeping the expensive-to-iterate C# surface minimal.
- **Information asymmetry is enforced by the orchestrator.** The Defuser receives only observations + the shared channel; the Expert receives only the manual PDF + the shared channel. Reasoning chains never cross (private scratchpads = unshared conversation histories).
- **Everything is an event** in an append-only JSONL log. Scoring is a pure function over the log, run in post-processing, so the headline metric is cheap to change.

## Components

### Game side (C#, forked from Twitch Plays KTANE)

- **Bridge server** — replaces TP's IRC client. Localhost TCP, newline-delimited JSON. Request/response: `observe`, `action`, `start_mission`, `timer` (pause/resume), `status`. Pushed events: strike, module solved, bomb defused/exploded.
- **Action executor** — feeds command strings into TP's existing per-module parsers, keeping TP syntax verbatim (`cut 3`, `press`, `hold`, `release on 5` — TP's hold/release handling encapsulates Button timing against the live timer). Responses report success, rejection (with reason), or strike.
- **Observation serializers** — one per supported module plus a bomb-level serializer (timer, strikes, serial number, batteries, indicators, ports, and the module list with IDs/types/faces/positions/solved-status). v1: Wires, Button, Keypad.
  - **Leakage invariant (central):** serializers describe only what a human could see — never solution state. Enforced by allowlist tests (see Testing).

### Harness side (Python)

- **Game client** — typed wrapper over the TCP protocol; the only component that knows the wire format.
- **Agent runtime** — `BaseAgent` holds the shared machinery: conversation history (the private scratchpad), provider client, system prompt, token accounting. `DefuserAgent(BaseAgent)` adds the tool-use loop and game-bound tools (`observe`, `act`, `send_message`, `end_session`). `ExpertAgent(BaseAgent)` adds manual-PDF handling and a single `respond(message) -> message` step (no tools; its reply is the message).
  - Provider layer: OpenRouter default, native Anthropic SDK side route (avoids OpenRouter fees on frontier models), selected per agent in config. Any pairing is valid.
- **Orchestrator** — runs the round loop (below), manages timer pause/resume around actions, enforces caps, ends the session on defusal, explosion, `end_session`, or cap.
- **Event log + scorer** — JSONL writer; separate `score.py` over run directories.
- **Config** — one TOML file fully describes a run: mission/seed, module set, per-agent provider+model, prompts version, caps. A copy is embedded in the run directory.

## Turn Protocol

A run proceeds in rounds:

1. **Orchestrator → Defuser:** the Expert's latest message (none in round 1) plus remaining-cap reminders.
2. **Defuser inner loop** (tool calls; timer paused): any sequence of `observe` (bomb- or module-level) and `act(module_id, command)`. Each `act` resumes the timer, executes, re-pauses, and returns the result including any strike and post-action module state. The loop ends on `send_message`, `end_session`, or the per-round action cap.
3. **Orchestrator → Expert:** the Defuser's message. The Expert sees only the message stream — if the Defuser doesn't describe it, the Expert doesn't know it.
4. **Expert → Defuser:** the reply routes back; next round begins.

Termination: defusal, explosion, `end_session` (the Defuser's prerogative), or round/token caps. Round 1 starts with no Expert message and no game instructions: the Defuser must observe and decide what to relay. The harness never summarizes game rules to either agent; the Expert's system prompt establishes its role and the attached manual.

Navigation is abstracted: addressing a module focuses it automatically (TP behavior). The informational side of examining the bomb survives — the Defuser must still notice and relay edgework — only camera choreography is gone. (A computer-use backend reintroducing navigation is an explicit future variant, out of scope here.)

## Scoring & Logging

Each run produces a self-contained directory:

```
runs/<timestamp>_<mission>_<defuser-model>/
├── config.toml          # exact copy of run config
├── events.jsonl         # the event log — single source of truth
├── ktane.log            # raw game logfile, archived as ground-truth cross-check
└── transcripts/         # full per-agent conversations, scratchpads included
```

Event types: `observation`, `action`, `action_result`, `strike`, `module_solved`, `message` (sender/recipient), `llm_call` (model, tokens, latency), `session_end` (reason). All events carry round number and wall-clock timestamps. Rule: **if it happened, it's an event.**

`score.py` reads run directories and emits metrics. Interim headline (constants in one place, trivially changeable):

- defused: `100 − 10·strikes`
- exploded / abandoned / capped: `(solved_modules / total_modules) · 50 − 5·strikes`

Any defusal beats any failure; partial progress counts; strikes hurt. Batch mode aggregates across runs/seeds into CSV + markdown summaries. The log retains everything needed to derive future metrics (defusal rate, per-module round-trips, tokens per solve, message lengths) without re-running bombs.

## Error Handling

- **Invalid Defuser command** → `act` returns *rejected* with TP's reason; logged; counts against the per-round action cap. No auto-correction — learning the action grammar is part of the task.
- **Game/bridge crash, socket loss** → run marked `aborted` (infrastructure), excluded from scoring aggregates. Never recorded as agent failure.
- **LLM API errors** → bounded retries with backoff, logged per provider route; persistent failure aborts as infrastructure.
- **Protocol non-compliance by agents** (never sending a message, runaway replies) → handled by caps (per-round actions, rounds, tokens). Hitting a cap is a scored outcome (`capped`): an agent that can't conclude is a benchmark result.
- **Leakage** → treated as the highest-severity bug class; guarded by per-module allowlist tests since it silently invalidates results.

## Testing

- **Fake bridge server (Python).** Scripted implementation of the bridge protocol with deterministic bombs. Orchestrator, agents (scripted, no LLM), caps, and logging are tested against it — fast, CI-friendly. The workhorse.
- **Scorer golden tests.** `score.py` is pure over `events.jsonl`: fixture logs (defusal, explosion, capped, aborted) with expected metrics; formula changes show up as fixture diffs.
- **Leakage tests.** Per-module fixtures of known bomb states and their observations; assert observations contain exactly the allowlisted human-visible fields. Allowlist (not blocklist), so new fields fail by default.
- **Oracle integration test (real game, no LLM).** A scripted agent reads the solution from the archived `ktane.log` and executes correct actions through the real bridge. Oracle failure ⇒ mod/bridge bug. Run before any benchmark batch; separates plumbing correctness from model ability.
- **LLM smoke test.** One end-to-end run, cheap OpenRouter model, Wires-only bomb; validates the full loop including provider plumbing.

Python development follows TDD. The C# mod is covered by the oracle test and leakage fixtures; in-Unity unit testing is poor return on effort here.

## Risks & Verification Items

- **TP codebase state** — the fork plan assumes TP's command handlers and mod APIs are adaptable; verify the repository's current structure and licensing before committing to the fork (first implementation task).
- **Mission seeding/reproducibility** — confirm the modding API can fix bomb composition (mission definitions) and whether exact RNG seeding is achievable; if not, reproducibility comes from logging the generated bomb rather than regenerating it.
- **Timer pause mechanics** — confirm pausing the countdown without pausing the game simulation is cleanly achievable in the mod API.
- **PDF manual delivery** — confirm PDF document input through OpenRouter for target Expert models; the Anthropic direct route supports it natively. Fallback: page images.
