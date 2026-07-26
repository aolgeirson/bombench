# TODO — bombench living status

Single source of truth for **what's done / in progress / open**, kept in sync with the
prose docs. When you finish or start something, tick the box here in the same change.

- **Orientation:** `continue.md` (the map). **Project guide:** `CLAUDE.md`.
- **Deep detail:** `docs/superpowers/` (design + plans), `docs/bridge-mod/HANDOFF.md` (live C# work).
- This file is the checklist; those files are the reasoning. If they disagree, fix both.

_Last updated: 2026-07-21._

---

## Legend

- `[x]` done & verified  ·  `[~]` in progress / partially done  ·  `[ ]` not started
- **(live)** = requires a running KTANE instance + the sandbox can't do it — a human must drive it.

---

## 1. Python harness (`src/bombench/`)

- [x] Orchestrator round loop, Defuser/Expert agents, information-asymmetry enforcement
- [x] Provider-neutral LLM layer (`providers.py`): OpenRouter default + Anthropic side route
- [x] Event log + pure-function scorer (`events.py`, `score.py`)
- [x] `tests/fake_bridge.py` fast double (Wires/Button/Keypad from a mission spec)
- [x] Leakage allowlist fixtures (`tests/test_leakage.py`) — mirror of the C# `SerializerTests`
- [x] No-LLM scripted player (`tests/scripted_player.py`)
- [x] **`aborted` run path** — `Orchestrator.run()` catches `InfrastructureError` → `session_end{reason:"aborted"}`, excluded from score/aggregate (`test_orchestrator.py`, `test_aggregate.py`)
- [x] **Observe-only loop cap** — per-turn iteration ceiling (`max_actions * 4`) so an observe-only model terminates as `capped` (`agents.py`, `test_defuser.py::test_observe_only_loop_is_capped`)
- [x] **DMG mission launch wired into the run flow** — `Orchestrator.run()` calls `game.start_mission(config.mission)` (raw DMG spec) before `observe`; generated composition logged in `run_start`; run-dir name slugged for spec chars (`orchestrator.py`, `run.py`, `test_orchestrator.py::test_run_launches_mission_via_dmg_and_logs_composition`)
- [x] **LLM retry/backoff** — SDK `max_retries=4` on both providers; persistent failure wrapped as `ProviderError(InfrastructureError)` (`providers.py`)
- [x] **Batch aggregation** — `aggregate.py` (CSV + markdown across runs); `end_session` counted as a scored outcome, not aborted (`test_aggregate.py`)
- [x] **Manual PDF asset present** — `assets/manual.pdf` (KTANE vanilla manual); wired via `expert.manual_pdf`

### Open (Python)

- [ ] **Verify OpenRouter PDF input actually works** end-to-end (gated `tests/test_manual_pdf_live.py`, needs `BOMBENCH_LIVE_LLM=1` + key). Anthropic-direct PDF path is by-construction; OpenRouter's `file` block is the unverified one.
- [ ] **Real-LLM smoke test** — cheap model, Wires-only, shakes out provider plumbing (gated `tests/test_smoke_live_llm.py`, needs `BOMBENCH_SMOKE_MODEL` + key). Not yet run against a real model.
- [ ] _Minor:_ run-dir mission slug in `run.py::main` is untested (logic is trivial; `execute_run` is covered).

## 2. C# bridge mod (`KtaneTwitchPlays/` — separate nested git, untracked by parent)

- [x] **Part B — Unity-free POCO core** (`Src/Bridge/Core/`): `IBombView`, `Protocol`, `ActResult`, `Serializers`, `Dispatcher`. On `master`. `dotnet test BridgeCore.Tests` → 21 green.
- [x] **Part C — Unity adapter** (`Src/Bridge/Unity/`) + transport swap in `Helpers/IRCConnection.cs`. On `master`. Builds headlessly via mono/msbuild (`-p:GameFolder=...`), no Unity editor.
- [x] **Part D — live in-game validation. DONE (2026-07-21).** Confirmed live: mod load, framing, `observe`, edgework, leakage allowlist, id-mapping, timer freeze/resume, `act` success + rejected, out-of-band strike events, **DMG launch, final-module `bomb_defused`, and full automated defusal.** Four earlier fixes (`bridge-partD-fix` `84fb6614`) **plus** four live-DMG bring-up fixes are on branch **`bridge-partD-fix-live`** (`58166985`).

### Open (C# / live) — reconciliation bookkeeping only

- [ ] **Merge `bridge-partD-fix-live` → `KtaneTwitchPlays` master.** `bridge-partD-fix-live` (`58166985`) contains `84fb6614` + the live-DMG commit. The old `bridge-partD-fix` (`84fb6614`) is held by a stale worktree from job `71c3b9d8` (`.claude/jobs/71c3b9d8/tmp/ktane-partD-fix`) — prune it, then `git branch -f bridge-partD-fix bridge-partD-fix-live` and merge to master.
- [ ] **Restore the stashed `master` working-tree artifacts** (Unity-editor `.meta`/`ProjectSettings` noise) with `git -C KtaneTwitchPlays stash pop` after switching back to master (stash: "bombench-session: unity-editor artifacts before partD-fix-live").

## 3. DMG (Dynamic Mission Generator) — the bomb launch path

- [x] **Python side wired** (see §1): `config.mission` is a raw DMG spec (`"1*Wires"`, `"1*Wires 1*Button 1*Keypad time:5:00"`), passed through `start_mission`; `fake_bridge._parse_spec` models the grammar; C# `MissionLauncher.LaunchViaDmg` replicates `DMGCommands.Run`.
- [x] **DMG installed + `MissionLauncher` validated live (2026-07-21).** Fixed the page-name match (live root is `PageOne`, no `(Clone)`), loop guard, null InputField/Run guards. `start_mission("1*Wires")` and `"3*Wires"` launch, solve, and defuse end-to-end via the bridge.
- [x] **End-to-end `tests/test_live_bridge.py`** — `test_start_mission_1_wires_defuses` + `test_start_mission_multi_module_defuses` implemented and **green** under `BOMBENCH_LIVE_BRIDGE=1`.

### Environment gotcha found live (2026-07-21)

DMG's `RunInteract` → Mod Selector `ProfileManager.GetActiveDisableList` throws `ArgumentNullException` (Intersect null `first`) when **no valid active profile** exists — the DMG "Run" button flashes red and nothing launches, for any spec. **Fix:** in the in-game Mod Selector, create/activate any profile so the disable list is empty-not-null. This is a third-party (Mod Selector ↔ DMG) bug, not ours. See `HANDOFF.md`.

### Live-bring-up runbook

1. Subscribe to *Twitch Plays: KTANE* + *Dynamic Mission Generator* on the Workshop; swap our DLL over the stock one; dummy IRC creds in `modSettings.json` (see `HANDOFF.md` "Install"). Build+install: `msbuild ... -p:GameFolder=... -p:Copy=true` then `cp Assets/Plugins/Managed/TwitchPlaysAssembly.dll "<mods>/Twitch Plays/"`.
2. Ensure a valid **active Mod Selector profile** exists (the DMG crash fix above).
3. Relaunch KTANE (a new DLL loads only at process start); in the setup room press **Connect** on the IRC holdable. Confirm: `ss -Htln | grep '127.0.0.1:8765 '` (never TCP-probe — single-client accept).
4. `BOMBENCH_LIVE_BRIDGE=1 uv run pytest tests/test_live_bridge.py -v`.

## 4. Eval suite

- [x] **Graded suite (T0–T2) committed** in `configs/suite/` (7 configs) + batch runner `src/bombench/suite.py` (`configs × reps → runs/ → summary.csv/.md`, with `--reps`/`--defuser-model`/`--expert-model` overrides) + `tests/test_suite.py`. Limited to Wires/Button/Keypad — the only modules the bridge serializes.
  - **T0 diagnostic** (×10): `1*Wires`, `1*Button`, `1*Keypad` — per-module skill in isolation.
  - **T1 repetition** (×10): `3*Wires`, `3*Button`, `3*Keypad` — addressing + consistency.
  - **T2 mixed** (×20): `1*Wires 1*Button 1*Keypad` — the headline number.
  - Run: `uv run python -m bombench.suite configs/suite --reps 1` (bridge up + active Mod Selector profile). Metrics per config via `aggregate.py`: defusal rate, mean score, mean strikes, mean solved-fraction.
- [ ] **Expand module coverage** (needs a bridge serializer + leakage fixtures per module): **Simon Says** (multi-turn), **Who's on First** (language grounding), **Memory** (stateful), then Complicated Wires / Morse / Wire Sequences / Password / Maze.
- [ ] **Run the suite live** end-to-end for real results (never done for T1/T2 yet).

## 5. Cross-cutting invariants (don't regress — see `CLAUDE.md`)

- [x] Information asymmetry enforced by the **orchestrator**, not prompts (Expert only ever gets the Defuser's message string).
- [x] **Event log is the single source of truth**; scoring is a pure function over it.
- [x] **Leakage rule**: observations never contain solution state. Python (`test_leakage.py`) and C# (`SerializerTests.cs`) allowlists must stay **identical**.
- [x] **Infrastructure failures abort unscored** (`InfrastructureError`); agent failures are scored outcomes. Don't blur the line.

## Test suite snapshot

`uv run pytest` → **75 passed, 6 skipped** (skips are all env-gated live tests: `test_live_bridge`, `test_manual_pdf_live`, `test_smoke_live_llm`). No network, <2s.

Live (2026-07-21, `BOMBENCH_LIVE_BRIDGE=1` against the running game): `test_start_mission_1_wires_defuses` + `test_start_mission_multi_module_defuses` **pass**. C# core `dotnet test BridgeCore.Tests` → **21 green**.
