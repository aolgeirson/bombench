# Bombench C# Bridge Mod — Design

Phase 2 of bombench: the game-side **bridge mod**, a fork of
[samfundev/KtaneTwitchPlays](https://github.com/samfundev/KtaneTwitchPlays) (MIT) that
replaces the Twitch/IRC transport with a localhost TCP/JSON bridge speaking the wire
contract the Python harness already encodes (`src/bombench/protocol.py`,
`src/bombench/game_client.py`, `tests/fake_bridge.py`).

Builds on:
- `docs/superpowers/specs/2026-06-11-bombench-design.md` — overall design and invariants.
- `docs/superpowers/research/2026-06-11-tp-ktane-recon.md` — verified TP codebase facts.

This spec covers **v1**: the bridge transport + dispatcher, bomb-level + Wires/Button/Keypad
observation serializers, timer pause control, DMG-based mission launch, and the Python-side
work needed to drive and test it (`start_mission` protocol support, an extended fake bridge,
and the oracle integration harness).

## Constraints that shape this design

| Constraint | Decision |
|---|---|
| **Build environment** | Write-blind. No local KTANE install on the dev/CI machine; the C# cannot be compiled or run here. The mod is authored as a spec-to-code artifact against the recon doc's verified API surface, and ships with a handoff verification checklist to be run on a machine with KTANE installed. |
| **Bomb definition** | Dynamic Mission Generator (DMG): the bridge accepts a text mission spec (e.g. `3*Wires time:5:00`) and launches via DMG by reflection (TP's `DMGCommands.cs` pattern). Reproducibility comes from logging the generated bomb composition, not from RNG seeding. |
| **Scope** | v1 bridge + 3 module serializers + the harness-side oracle integration test. The `aborted` run path, batch aggregation, and provider retry/backoff remain deferred. |
| **What stays put** | `OnMessageReceived`/`SendMessage` signatures, all `ComponentSolver` subclasses, and every GameObject. No Unity-editor asset-bundle rebuild (that would need the Unity 5.x editor). |

## Key realization: dispatcher, not just transport

The recon doc's insertion plan — "synthesize an `IRCMessage` from each JSON line and let TP's
chat-command parser run" — is only half right. Cross-reading it against the harness's actual
wire contract shows the harness speaks **request/response RPC** (`observe`, `act`, `timer`,
`status`, `start_mission`, each carrying an `id`), not a chat-command stream.

- Only **`act`** maps onto TP's existing command execution (feed a `!<module> <command>` string
  through the solver path, preserving the Button hold/release timing the recon verified is
  encapsulated against the live timer).
- `observe`, `status`, `timer`, and `start_mission` are **direct state queries / control calls**
  with no chat-command analogue. They need their own handlers.

So the transport swap (byte-level I/O in `IRCConnection.cs`) is necessary but not sufficient;
the design adds a small **request dispatcher** above it.

## Architecture (game side)

```
harness ──TCP newline-JSON──> IRCConnection (TcpListener, JSON reader)
                                   │  inbound queue (thread-safe)
                                   ▼
                              BridgeServer  ── main-thread coroutine pump
                                   │
            ┌──────────────────────┼───────────────────────────┐
            ▼                      ▼                            ▼
   act → TP command path    observe/status →            timer → SetRateModifier
   (single-in-flight,       Serializers/*               start_mission → DMG reflect
    delta-based result)     (allowlist fields)
                                   │
                              outbound writer (lock-serialized):
                              events pushed BEFORE the response that caused them
```

### Components

**1. Transport swap — `Helpers/IRCConnection.cs` (modify in place).**
Replace `ConnectToIRC()` with a `TcpListener` bound to `127.0.0.1:<port>`. Replace the IRC
read loop with a newline-JSON reader that parses each line into a request object and enqueues
it. Drop BouncyCastle, SSL, and PING/PONG. Keep `OnMessageReceived`/`SendMessage` signatures
intact — they now serve only the `act` path, so the ~50 downstream call sites stay untouched.

**2. Bridge dispatcher — `Bridge/BridgeServer.cs` (new).**
Socket I/O runs on a background thread feeding a thread-safe inbound queue. A main-thread
coroutine pump (Unity solvers are coroutine-bound) drains the queue and dispatches by request
`type`. The outbound writer is lock-serialized and obeys the framing contract: **pushed event
lines are written before the response that triggered them**; every response carries
`id`/`ok`/`data`/`error`.

**3. Action execution — single-act-in-flight.**
The harness is turn-based and pauses the timer, so **exactly one `act` is ever live**. This
collapses the otherwise-hard problem of correlating an async coroutine command back to a
request `id`:
- Snapshot `Bomb.NumStrikes` and the solved-module count before dispatch.
- Synthesize the TP command string and route it through the existing command path.
- Intercept the solver's `SendMessage` output during the in-flight window to capture a
  rejection `reason`.
- On command-coroutine completion, compute the result from the deltas:
  solved-count increased → `success`; strikes increased → `strike`; neither, with rejection
  output → `rejected` (reason = captured text). Result dict:
  `{"result", "strikes", "bomb": "active"|"defused"|"exploded", "reason"?}`.

The exact "command finished" hook in TP's command queue is an implementation-time lookup; the
single-in-flight assumption is what makes any such hook sufficient.

**4. Observation serializers — `Bridge/Serializers/` (new).**
- `BombSerializer`: `timer` (`Bomb.GetTimer().TimeRemaining`), `strikes` + `NumStrikesToLose`,
  `serial`, `batteries`, `indicators` (`{label, lit}`), `ports`, and `modules`
  (`{id, type, face, position, solved}`). Edgework comes from the widget queries TP's
  `FillEdgework()` already uses — read structured fields directly rather than the
  `EdgeworkText.text` blob.
- `WiresSerializer`, `ButtonSerializer`, `KeypadSerializer`: each emits only that module's
  human-visible state (wire colors; button color + label; keypad symbols).
- **Module-id mapping:** the harness addresses modules by integer `id`; TP uses position codes.
  Assign ids by enumeration order of solvable modules at spawn, recorded once and stable for
  the run.

**5. Timer control — `timer` request → `TimerComponent.SetRateModifier(running ? 1f : 0f)`**
(public API, recon-verified; `0` freezes the countdown without pausing the simulation).

**6. Mission launch — `start_mission` request.**
Carries a text mission spec. The bridge invokes DMG by reflection (the pattern TP's
`DMGCommands.cs` already uses), waits for the bomb to finish spawning, then returns the
generated module composition (ids/types/faces/positions) in the response `data` so the harness
logs the exact bomb for reproducibility.

**7. Lifecycle events.**
Reuse TP's existing strike/solve/defuse/explode hooks (subscribed in `TwitchGame`) to push
`strike`, `module_solved`, `bomb_defused`, `bomb_exploded` event lines.

### The leakage invariant (central, unchanged)

Serializers describe only what a human at the bomb could see — never solution state. This is
enforced as an **allowlist**: each serializer has a fixed, documented field set; a field not on
the list cannot be emitted. The Python side guards it with per-module fixtures (the
`test_module_observation_shows_wires_only` pattern), extended here to Button and Keypad.

## Architecture (harness side — testable in this repo)

The C# cannot run in CI, but the protocol surface it must honor can be exercised against the
fake bridge. This plan adds:

**1. `start_mission` support.** `protocol.py` already lists the type; add `GameClient.start_mission(spec)`
and a fake-bridge handler that builds a bomb from a (minimal) mission spec.

**2. Extended fake bridge.** Today's `FakeBomb` is one hard-coded Wires module. Generalize it to
hold multiple modules of types Wires/Button/Keypad, built from a mission spec, each with its own
visible-state serializer and `act` semantics — mirroring what the real serializers will expose,
so harness paths (multi-module observe, per-module act, mission launch) are covered before the
mod exists.

**3. Oracle integration harness.** A scripted (no-LLM) agent that reads the solution from an
archived `ktane.log` and plays correct actions through a `GameClient`. Against the real bridge
this separates plumbing bugs from model ability; in this repo it is unit-tested against the
extended fake bridge (a known-solution bomb), with the real-bridge run as the handoff gate.

## Testing strategy (write-blind)

- **C# — review-only.** No in-repo build or unit tests. Correctness rests on: authoring against
  the recon doc's verified APIs, the documented allowlist per serializer, and a **handoff
  verification checklist** (build the DLL on a KTANE machine, install it, run the oracle test,
  confirm timer pause and leakage by inspection). The checklist is part of the plan's final task.
- **Python — full TDD**, as in the harness plan: `start_mission` client + protocol round-trip,
  extended fake bridge with multi-module bombs, Button/Keypad leakage fixtures, and the oracle
  harness unit-tested against a known-solution fake bomb. All tests stay offline.

## Risks & verification items

- **Command-completion hook.** Capturing when a TP command coroutine finishes (to compute the
  `act` result) needs the exact API in TP's command queue. Mitigated by single-act-in-flight,
  but it is the first thing to confirm when a build machine is available.
- **DMG reflection surface.** DMG is a separate mod invoked by reflection; its entry points must
  be confirmed against the installed DMG version. Fallback: static KMMission assets (rejected for
  v1 flexibility, but a known alternative).
- **Module-id stability.** Enumeration-order ids must be stable across the observe/act lifecycle
  of a single bomb; confirm spawn order is deterministic per run.
- **Widget query completeness.** Structured edgework fields (batteries per holder, indicator
  lit-state, port types) must come through the widget API, not the text blob; confirm field
  availability on a real bomb.
- **net35 / Mono build.** The DLL targets net35 and references non-redistributable game DLLs;
  the build machine needs a local KTANE install. BouncyCastle is removable with the IRC transport.
