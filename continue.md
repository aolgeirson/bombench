# continue.md — start here (for agents picking up bombench)

Orientation for continuing this project. Read this first, then `CLAUDE.md`, then the specific
doc for whatever you're working on. Authoritative detail lives in the linked docs; this file is
the map + current status + decisions + how to proceed.

_Last updated: 2026-06-27._

---

## 1. What bombench is (one paragraph)

A benchmark harness built on *Keep Talking and Nobody Explodes* (KTANE). Two LLM agents — a
**Defuser** (sees/operates the bomb via tools) and an **Expert** (holds the manual PDF, never sees
the bomb) — collaborate over a message channel. The Python harness (this repo) drives the agents
and talks newline-delimited JSON over TCP to a **game-side C# bridge mod** (a fork of Twitch Plays
KTANE). Everything that happens is logged as events; scoring is a pure post-processing function
over the log. The mod is intentionally dumb (serialize visible state, run commands, pause/resume
the timer); all benchmark logic is in Python.

## 2. Repository layout & the nested repo

- This repo (**bombench**, Python harness + all docs). Git: `master`.
- **`KtaneTwitchPlays/`** — the C# bridge mod. **A separate git repo nested in this one, untracked
  by the parent** (it shows as `?? KtaneTwitchPlays/` in `git status`; commit inside it
  separately). Fork of `github.com/samfundev/KtaneTwitchPlays` (MIT). Git: `master` +
  `bridge-partD-fix`.

## 3. Where the docs are

| Doc | What it covers |
|---|---|
| `CLAUDE.md` | Project guide: architecture, invariants, wire contract, status, commands. |
| `docs/superpowers/specs/2026-06-11-bombench-design.md` | Overall design + the load-bearing invariants. |
| `docs/superpowers/plans/2026-06-11-bombench-harness.md` | Python harness plan (complete). |
| `docs/superpowers/research/2026-06-11-tp-ktane-recon.md` | Early TP recon (superseded on specifics by the in-tree C# source). |
| `docs/superpowers/specs/2026-06-23-bombench-csharp-mod-design.md` | The C# mod design (POCO core + IBombView seam + Unity adapter; testing strategy). |
| `docs/superpowers/plans/2026-06-23-bombench-csharp-mod.md` | The C# mod implementation plan (Parts A-D, task-by-task with code). |
| **`docs/bridge-mod/HANDOFF.md`** | **Most current.** Live (Part D) build/install/repro, the 4 live-found fixes, the open bug, next steps, the Wires solver. |

## 4. What has been done

**Phase 1 — Python harness:** complete, on bombench `master`. Orchestrator, Defuser/Expert agents,
provider-neutral LLM layer (OpenRouter default + Anthropic side route), event log, scorer, config,
and `tests/fake_bridge.py` (the fast test double). ~61 tests, `<1s`, no network.
Includes the mod-support **Part A** additions: `GameClient.start_mission`, multi-module
`tests/fake_bridge.py` (Wires/Button/Keypad from a mission spec), `tests/test_leakage.py`
(allowlist fixtures), `tests/scripted_player.py` (no-LLM known-solution player).

**Phase 2 — C# bridge mod** (`KtaneTwitchPlays/`):
- **Part B — Unity-free POCO core** (`TwitchPlaysAssembly/Src/Bridge/Core/`: `IBombView`, `Protocol`,
  `ActResult`, `Serializers`, `Dispatcher`): done, on `KtaneTwitchPlays` master. NUnit-tested
  (`BridgeCore.Tests/`, 21 green via `dotnet test`).
- **Part C — Unity adapter** (`Bridge/Unity/`: `UnityBombView`, `BridgeServer`, `MissionLauncher`;
  transport swap in `Helpers/IRCConnection.cs`): done, on `KtaneTwitchPlays` master. Whole net35
  assembly compiles headlessly via mono.
- **Part D — live in-game validation:** IN PROGRESS. The bridge has been driven against the real
  running game. **Validated:** mod load, JSON framing, `observe` (bomb + all 3 modules), structured
  edgework, leakage allowlist exact, module-id mapping, timer freeze/resume, `act` success +
  rejected (with real rejection text), reconciler out-of-band `strike` events. Four fixes found
  live are on branch **`bridge-partD-fix`** (see section 6).

## 5. Decisions made (and why)

**Original design** (`2026-06-11-bombench-design.md`): fork TP + local TCP/JSON bridge; v1 modules =
Wires/The Button/Keypad; timer paused except during `act` (turn-based); log-everything +
post-process scoring; real manual PDF for the Expert; OpenRouter default / Anthropic-direct side
route, per-agent; navigation abstracted (modules addressed by id). Information asymmetry is enforced
by the **orchestrator**, not prompts. The **leakage rule** (observations never contain solution
state) is the highest-severity invariant.

**Mod design** (`2026-06-23-...-mod-design.md`, decided during this work):
- The harness speaks **request/response RPC**, not a chat stream — so the mod is a **dispatcher**,
  not just a transport swap.
- Split the mod at an **`IBombView` seam**: a **Unity-free POCO core** (testable with NUnit) + a
  thin **Unity adapter**. This keeps the tricky logic on the testable side of the line.
- **Testing = two self-contained layers** (chosen over alternatives): NUnit over the POCO core +
  Python `fake_bridge` as the fast workhorse, plus a deterministic, **env-gated live
  scripted-player suite** (`tests/test_live_bridge.py`) as the only thing that exercises the Unity
  adapter. Don't use LLMs to validate bridge code (conflates model ability with code bugs).
- **Bomb launch = Dynamic Mission Generator (DMG)** via its UI (`start_mission`).
- Renamed the "oracle" to **scripted-player**.

**Discovered during Part D** (`docs/bridge-mod/HANDOFF.md`):
- **Not write-blind:** the mod builds **headlessly via mono/msbuild — no Unity editor** (only needed
  for asset bundles, which v1 doesn't touch). KTANE is installed locally; game DLLs resolve via the
  `GameFolder` msbuild property.
- **Install = Workshop TP + DLL swap** (KTANE loads asset bundles, not loose DLLs), with a
  dummy-valid `modSettings.json` so `Connect()` reaches the bridge.
- **Vanilla `Player.log` does not log solutions** → the "scripted-player reads the answer from
  ktane.log" idea is dead for vanilla. Use deterministic solvers (Wires solver is in HANDOFF) or
  DMG seeded/known missions.

## 6. Git state (as of last update)

- **bombench `master`** `2ce4eaa` — Phase 1 + all docs.
- **`KtaneTwitchPlays` `master`** `1d4deaf2` — Parts B + C.
- **`KtaneTwitchPlays` `bridge-partD-fix`** `84fb6614` — 4 commits ahead of master, **not merged**,
  the live-found Part D fixes:
  1. `0d6e9f9c` lazy module-id refresh (empty `modules` bug)
  2. `d2e23998` robust pump: re-accepting `ReadLoop`, resilient `SendToBridge`, guarded reconciliation
  3. `e3629cbc` no duplicate `module_solved` (reconciler vs act path)
  4. `84fb6614` survive bomb teardown so a final-module `act` reports `success` + `bomb_defused`
     — **built + installed, in-game re-test interrupted; this is the one open verification.**

Everything is local; nothing pushed to any remote.

## 7. What needs to be done (priority order)

1. **Finish Part D.** Re-verify fix `84fb6614` → `bomb_defused` (repro in HANDOFF "NEXT STEPS"),
   then `git checkout master && git merge --ff-only bridge-partD-fix` in `KtaneTwitchPlays`, rebuild,
   re-swap the DLL.
2. **DMG `start_mission` + full live suite.** Install DMG; validate `MissionLauncher`'s UI launch;
   run `tests/test_live_bridge.py` end-to-end (env-gated by `BOMBENCH_LIVE_BRIDGE=1`).
3. **`aborted` run path** (spec'd): on bridge crash/socket loss emit `session_end{reason:"aborted"}`
   and exclude from aggregates.
4. **Manual PDF asset** (`expert.manual_pdf`): real KTANE manual; verify OpenRouter PDF input.
5. **Real-LLM smoke test** (cheap model, Wires-only) to shake out provider plumbing.
6. **Batch aggregation** (CSV/markdown across runs/seeds) + LLM retry/backoff in `providers.py`.

## 8. How to work in this repo (agent notes)

- **Python:** `uv sync`; `uv run pytest` (full suite, no network). TDD; the wire contract is in
  `src/bombench/protocol.py` + `tests/fake_bridge.py`.
- **C# core:** `cd KtaneTwitchPlays && dotnet test BridgeCore.Tests` (net8, no game).
- **C# mod build (headless):** see HANDOFF "Build" — `msbuild ... -p:GameFolder=... -p:Copy=true`.
- **Live game:** see HANDOFF "Install"/"Run". Bridge on `127.0.0.1:8765`; a new DLL needs a full
  KTANE relaunch; start the bridge via the in-game IRC Connection Manager holdable; detect it with
  `ss -Htln | grep 127.0.0.1:8765` (never TCP-probe — single-client accept, though `ReadLoop` now
  re-accepts after disconnects).
- **Editing under the bg-isolation guard:** file edits in the shared checkout may be rejected until
  you `EnterWorktree`. The nested `KtaneTwitchPlays` repo is NOT in a parent worktree — to edit it
  isolated, make a worktree of `KtaneTwitchPlays` itself, ideally **outside** the bombench checkout
  (e.g. under the job tmp dir) so the guard doesn't apply; commit to its own git; merge its branch
  to `KtaneTwitchPlays` master.
- **Keep the two leakage allowlists identical:** `tests/test_leakage.py` (Python) and
  `BridgeCore.Tests/SerializerTests.cs` (C#).
