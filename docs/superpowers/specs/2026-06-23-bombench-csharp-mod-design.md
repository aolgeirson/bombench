# Bombench C# Bridge Mod — Design

Phase 2 of bombench: the game-side **bridge mod**, a fork of Twitch Plays KTANE (TP) that
replaces the Twitch/IRC transport with a localhost TCP/JSON bridge speaking the wire contract
the Python harness already encodes (`src/bombench/protocol.py`, `src/bombench/game_client.py`,
`tests/fake_bridge.py`).

The TP source is already vendored in this workspace at **`./KtaneTwitchPlays`** (a nested git
checkout: the full Unity project, `TwitchPlaysAssembly/Src/`, and `Assets/Plugins/Managed/`
holding `KMFramework.dll`/`Newtonsoft.Json.dll`). It builds via Unity (or msbuild with
`$(GameFolder)` pointing at a KTANE install). API references below are to real symbols verified
against that checkout.

Builds on:
- `docs/superpowers/specs/2026-06-11-bombench-design.md` — overall design and invariants.
- `docs/superpowers/research/2026-06-11-tp-ktane-recon.md` — earlier TP recon (superseded on
  specifics by the in-tree source).

This spec covers **v1**: the bridge transport + dispatcher, bomb-level + Wires/Button/Keypad
observation serializers, timer pause control, DMG mission launch, the Python-side `start_mission`
support and multi-module fake bridge, and the test architecture (C# unit tests over a Unity-free
core, the Python fake-bridge workhorse, and a deterministic live interaction suite).

## Constraints that shape this design

| Constraint | Decision |
|---|---|
| **Build environment** | TP is local and buildable. C# is built in Unity (the author may ask the human to compile). Not write-blind — real symbols are read from `./KtaneTwitchPlays`. |
| **Bomb definition** | Dynamic Mission Generator (DMG): the bridge launches a bomb from a text mission spec (e.g. `3*Wires time:5:00`). Reproducibility comes from logging the generated composition, not RNG seeding. **DMG launch is UI-driven** (`DMGCommands.Run` types into the DMG page's InputField and clicks Run via `PageNavigation` reflection); the bridge must be on the DMG page to launch. |
| **Scope** | v1 bridge + 3 module serializers + the test architecture below. The `aborted` run path, batch aggregation, and provider retry/backoff remain deferred. |
| **What stays put** | `OnMessageReceived`/`SendMessage` signatures (`IRCConnection.cs:1088/695`), all `ComponentSolver` subclasses, and every GameObject. No Unity-editor asset-bundle rebuild. |

## Two structural decisions

### 1. Dispatcher, not just transport

The harness speaks **request/response RPC** (`observe`, `act`, `timer`, `status`,
`start_mission`, each carrying an `id`), not a chat-command stream. Only **`act`** maps onto TP's
existing command execution; `observe`/`status`/`timer`/`start_mission` are direct state
queries/control calls with no chat analogue. So the transport swap (byte-level I/O in
`IRCConnection.cs`) is necessary but not sufficient — the design adds a **request dispatcher**.

### 2. A Unity-free core behind an `IBombView` seam

`TwitchPlaysAssembly` references `UnityEngine`/`Assembly-CSharp` pervasively, so the full
assembly can only run inside the game and cannot be unit-tested standalone. The bridge is
therefore split:

- **Bridge core (POCO, no `UnityEngine`):** request parsing, dispatch, response/event framing,
  the act-result-from-deltas computation, serializer *shaping* (DTO → allowlisted JSON), and
  module-id assignment. It touches the game **only** through an `IBombView` interface. This
  compiles into both the mod and a standalone NUnit test project, so it gets real TDD.
- **Unity adapter (`UnityBombView : IBombView`, the transport, the `BridgeServer` MonoBehaviour
  pump, DMG launch):** the thin layer that reads live game state and routes commands. Kept as
  dumb as possible — mostly field copies — so the untested surface is minimal. Covered by the
  live interaction suite and review.

The seam keeps the genuinely tricky logic (delta→result, allowlist shaping, framing order) on
the testable side of the line.

## Architecture (game side)

```
harness ──TCP newline-JSON──> IRCConnection (TcpListener + JSON reader; transport only)
                                   │  inbound queue
                                   ▼
                       BridgeServer (MonoBehaviour pump, Update) ── main thread
                                   │  drives ↓
                       ┌─────────── Bridge core (POCO) ───────────┐
                       │  Protocol · Dispatcher · ActProcessor    │
                       │  Serializers · ModuleRegistry            │
                       └──────────────────┬───────────────────────┘
                                          │ IBombView
                                   UnityBombView (reads TwitchGame/TwitchBomb/components,
                                   routes act via Solver.RespondToCommand, SetRateModifier)
```

### Request handling

- **`observe`** → `IBombView.ReadBomb()` (no `module_id`) or `ReadModule(id)`; the core shapes the
  DTO into allowlisted JSON.
- **`act`** → single-act-in-flight (the harness is turn-based and pauses the timer, so exactly one
  act is ever live). The core: snapshots strikes (`TwitchBomb.StrikeCount` → `Bomb.NumStrikes`)
  and the module's `Solved` flag, drives `IBombView.ExecuteCommand(id, command)` (the adapter runs
  the module's `ComponentSolver.RespondToCommand` coroutine to completion, which already loops
  until strike/solve), captures any rejection text the solver emitted via `SendMessage`, then
  computes the result by a **pure function** of the deltas: solved↑ → `success`; strikes↑ →
  `strike`; neither + rejection → `rejected`. `IEnumerator` is framework-free, so the act
  coroutine lives in the core and is driven to completion by an NUnit pump in tests.
- **`timer`** → `IBombView.SetTimerRunning(bool)` → `Bomb.GetTimer().SetRateModifier(running ? 1f : 0f)`
  (freeze the countdown without pausing the simulation; confirm the freeze value in-game — TP also
  achieves a stop via a negative rate).
- **`status`** → strikes + phase (`active`/`defused`/`exploded`, from `Bomb.HasDetonated` /
  `TwitchBomb.IsSolved()`).
- **`start_mission`** → the adapter performs the DMG UI launch, waits for the bomb to spawn, the
  core builds the `ModuleRegistry`, and the response returns the generated composition.

### Framing & events

The outbound writer is lock-serialized; **pushed event lines are written before the response that
triggered them**. Lifecycle events (`strike`, `module_solved`, `bomb_defused`, `bomb_exploded`)
are emitted from the act path (single-in-flight) and/or TP's existing notifications.

### Module identity & visible state

Modules are enumerated from `TwitchGame.Instance.Modules` (`List<TwitchModule>`); integer ids are
assigned by enumeration order at spawn and stable for the run. Per-module visible state, read by
the adapter into DTOs:
- **Wires** — `((WireSetComponent)m.BombComponent).wires` → wire colors.
- **Button** — `((ButtonComponent)m.BombComponent).button` → button color + label text.
- **Keypad** — `((KeypadComponent)m.BombComponent).buttons` → symbol identities (addressed 1–4).

The exact color/label/symbol getters on those components are the thinnest unverified spots; they
are confirmed when first compiled in Unity (Part C tasks name the candidate members).

### Edgework

`UnityBombView.ReadBomb()` reuses TP's widget queries (`TwitchBomb.QueryWidgets<T>(KMBombInfo.QUERYKEY_*)`):
serial (`["serial"]`), batteries (`["numbatteries"]`), indicators (`["label"]`, `["on"]`→`lit`),
ports (`["presentPorts"]`) — structured fields, **not** the `EdgeworkText.text` blob.

## The leakage invariant (central, unchanged)

Serializers emit only what a human at the bomb could see — never solution state. Enforced as an
**allowlist**: each serializer has a fixed, documented field set; a field not on the list cannot
be emitted. Guarded three ways: the core serializer's allowlist unit tests (NUnit), the Python
leakage fixtures, and a value cross-check in the live suite (observed wire colors etc. must match
the generated bomb in `ktane.log`).

## Test architecture (option: two self-contained layers)

1. **C# bridge-core unit tests (NUnit, fast, no game).** Protocol round-trip, dispatch routing,
   the act-result truth table, serializer shaping + allowlist, id assignment — all against an
   in-memory `FakeBombView`. Real TDD. Added as a standalone test project (none exists today);
   the core sources compile into both the mod and the test project.
2. **Python harness tests (pytest vs `fake_bridge`).** Unchanged role: orchestrator, agents,
   client. `fake_bridge.py` is extended to build multi-module bombs (Wires/Button/Keypad) from a
   mission spec — the harness's fast double, **not** a substitute for testing the real bridge.
3. **Live interaction suite (pytest, env-gated `BOMBENCH_LIVE_BRIDGE=1`, deterministic, no LLM).**
   The one layer that exercises the Unity adapter — the real serializer reads, command routing,
   timer, and DMG launch — which neither unit layer can touch. A **scripted-player** learns each
   bomb's solution from the freshly-written `ktane.log` and asserts on the wire protocol. ~7
   scenarios (per-module happy/error paths + a combined bomb); run before any benchmark batch.
   Removing the LLM makes every failure unambiguously a code bug.
4. **Model smoke test (env-gated, end-to-end).** A single cheap-model run, explicitly plumbing-only
   — never a correctness gate for the bridge.

The minimal live matrix (per module type, fresh single-module DMG bomb so a failure localizes):
`start_mission` composition; `observe` field set == allowlist **and** values cross-checked against
`ktane.log`; correct `act` → `success` + `module_solved`/`bomb_defused` events before the response;
wrong `act` → `strike`; garbage `act` → `rejected` (no strike); timer frozen between acts; plus one
combined `1*Wires 1*Button 1*Keypad` bomb for id-mapping + full defusal.

## Risks & verification items

- **Visible-state getters** on `WireSetComponent`/`ButtonComponent`/`KeypadComponent` — exact
  member names confirmed at first Unity compile; read only rendered state, never the solver answer.
- **DMG launch preconditions** — UI-driven; the bridge must be on the DMG page and DMG must be
  installed. Fallback: static KMMission asset by name.
- **Timer freeze value** — `SetRateModifier(0f)` assumed to freeze; confirm in-game.
- **Command completion for non-strike/non-solve commands** — `RespondToCommand` loops until
  strike/solve; confirm a rejected/garbage command's coroutine still terminates promptly so `act`
  returns. Single-in-flight bounds the risk.
- **net35 build + Unity** — the mod targets net35 with game-DLL references; the NUnit test project
  targets a modern framework and references only the POCO core + Newtonsoft.Json.
