# Bridge Mod — Build & Live-Validation Handoff

State of the C# bridge mod (`KtaneTwitchPlays/`) and how to resume Part D (live in-game
validation). Companion to the spec/plan under `docs/superpowers/`.

## TL;DR status

- **Part B (POCO core)** and **Part C (Unity adapter)** are done and on `KtaneTwitchPlays`
  master (`1d4deaf2`). The whole net35 assembly compiles headlessly; `dotnet test BridgeCore.Tests` → 21 green.
- **Part D (live): DONE (2026-07-21).** The bridge has been driven end-to-end against the real
  running game: a bridge `start_mission("1*Wires")` **launches via DMG, is solved by the
  deterministic solver, and the final-module `act` emits `success` + `module_solved` +
  `bomb_defused`** — no crash. `"3*Wires"` multi-module defuse also passes. The env-gated
  `tests/test_live_bridge.py` DMG tests are green under `BOMBENCH_LIVE_BRIDGE=1`.
- **Branch state:** the four earlier fixes (`84fb6614`) **plus** four live-DMG bring-up fixes
  are committed on **`bridge-partD-fix-live`** (`58166985`). Not yet merged to master — see
  "Reconciliation" below. The old `bridge-partD-fix` (`84fb6614`) is held by a stale worktree
  from another job (`.claude/jobs/71c3b9d8/tmp/ktane-partD-fix`).

## Live-DMG bring-up — what was found & fixed (2026-07-21)

Driving the real game surfaced four more bugs (all fixed in `58166985`, all verified live):

1. **`MissionLauncher` hung forever.** The setup-room root page is named `PageOne` live (no
   `(Clone)`); the exact-match nav loop never exited and spun `HandleCancel()` (NRE each frame).
   Fix: match `PageOne`/`Home` by prefix, cap the cancel loop, only cancel when a page can be
   popped, guard null InputField/Run button, log the live page name.
2. **A launch failure hung the harness.** `Dispatcher.start_mission` is a coroutine and the
   driver (`BridgeServer`) has no catch, so a throw sent no response. Fix: step `MoveNext` in a
   try/catch and send `Protocol.Error` on throw.
3. **No-bomb `observe` crashed** (`Bombs[0]` → ArgumentOutOfRange). Fix: `ReadBomb` returns a
   clean terminal readout when the bomb is gone; `Phase` is `"none"` for a never-started bomb.
4. **`SetTimerRunning` crashed on the final solve.** A winning `act` clears `Bombs` and the
   harness calls `set_timer(False)` right after — `Bombs[0]` threw and would have mis-scored a
   defusal as `aborted`. Fix: no-op when the bomb is gone.

## Multi-bomb suite fix (2026-07-22) — NOT YET BUILT/VERIFIED

**Symptom:** running a suite (many bombs, one bridge) hung after the *first* defusal.
**Cause:** `MissionLauncher.LaunchViaDmg` requires the setup room, but a finished bomb leaves
the game in `KMGameInfo.State.PostGame` (results screen) — it only auto-returns to Setup on a
training-mode explosion (`TwitchGame.DelayBombResult`). So the second `start_mission`'s DMG
navigation never found `PageNavigation` and blocked.
**Fix:** new `MissionLauncher.EnsureSetupRoom()`, called first in `UnityBombView.StartMission`.
Mirrors TP's own `RunMissionCoroutine` (GlobalCommands.cs): if in `PostGame`, press
`PostGameCommands.Continue()`; if in `Gameplay` (a mid-bomb abort), `ReturnToSetupState()`;
poll to `Setup` under a 30s deadline. No-op on a fresh start (already Setup), so first launches
are unchanged.
**Status:** code only. Could **not** compile here — this box's `msbuild`/Mono (6.12) crashes at
startup (`System.Native` `GetRandomBytes` DllNotFoundException), unrelated to the change.
**TODO:** rebuild the DLL (see Build section), re-swap it in, then run a ≥2-rep suite against
the live bridge to confirm bomb 2+ launches. Also confirm the abort-recovery (`Gameplay`) branch.

**Third-party gotcha (not our code):** DMG's `RunInteract` → Mod Selector
`ProfileManager.GetActiveDisableList` throws `ArgumentNullException` (Intersect null `first`)
when there is **no valid active Mod Selector profile** — the DMG Run button flashes red and
nothing launches, for any spec. Fix: create/activate any profile in the in-game Mod Selector.

## Reconciliation (bookkeeping, not yet done)

1. Prune the stale worktree: `git -C KtaneTwitchPlays worktree prune` (removes the dead
   `71c3b9d8` registration if its dir is gone; else `git worktree remove --force <path>`).
2. `git -C KtaneTwitchPlays branch -f bridge-partD-fix bridge-partD-fix-live`, then
   `git checkout master && git merge --ff-only bridge-partD-fix-live` (fast-forwards master past
   `84fb6614` + `58166985`). Rebuild + re-swap the DLL is already current (installed build IS
   `58166985`).
3. Restore the stashed master artifacts: after `git checkout master`, `git stash pop` (stash
   "bombench-session: unity-editor artifacts before partD-fix-live" — Unity-editor `.meta`/
   `ProjectSettings` noise, not real changes).

## Build (headless, no Unity editor)

The mod is a net35 class library. The Unity editor is only needed to rebuild the asset bundle
(GameObjects) — we don't touch those. KTANE is installed locally, so the game DLLs resolve.

```bash
GF="/home/laptop-main/.local/share/Steam/steamapps/common/Keep Talking and Nobody Explodes/"
cd KtaneTwitchPlays/TwitchPlaysAssembly
msbuild TwitchPlaysAssembly.csproj -t:Restore -p:Configuration=Release "-p:GameFolder=$GF" -v:minimal
msbuild TwitchPlaysAssembly.csproj -p:Configuration=Release "-p:GameFolder=$GF" -p:Copy=true -v:minimal
```
- `-p:Copy=true` makes the csproj post-build a no-op (otherwise it `cp`s the DLL into the game's
  `mods/` with literal backslashes on Linux — junk). Output DLL: `KtaneTwitchPlays/Assets/Plugins/Managed/TwitchPlaysAssembly.dll`.
- A fresh worktree needs the `-t:Restore` first (NuGet `obj/` not present).
- Tools present on this machine: `mono`, `msbuild` (Mono 16.10), `dotnet` (8 + 10), `monodis`/`ikdasm` (to disassemble `Assembly-CSharp.dll` for member lookups).

## Install into KTANE (Workshop + DLL swap)

KTANE loads mods as Unity asset bundles, not loose DLLs, so we reuse the stock mod's bundle:

1. Subscribe to **Twitch Plays: KTANE** on the Steam Workshop; it lands in
   `…/Keep Talking and Nobody Explodes/mods/Twitch Plays/` (`mod.bundle`, `modInfo.json`,
   `modSettings.json`, `TwitchPlaysAssembly.dll`).
2. Back up + swap our build over the stock assembly:
   ```bash
   MOD="…/Keep Talking and Nobody Explodes/mods/Twitch Plays"
   cp "$MOD/TwitchPlaysAssembly.dll" "$MOD/TwitchPlaysAssembly.dll.stock-backup"   # (already done)
   cp KtaneTwitchPlays/Assets/Plugins/Managed/TwitchPlaysAssembly.dll "$MOD/TwitchPlaysAssembly.dll"
   ```
   Backups already exist in the mod folder: `TwitchPlaysAssembly.dll.stock-backup`,
   `modSettings.json.stock-backup`. **To revert to stock TP, copy those back.**
3. **`modSettings.json` must hold dummy-valid IRC creds** or `IRCConnection.Connect()` rejects
   it before starting the bridge. It is currently set to:
   ```json
   {"authToken":"oauth:abcdefghij0123456789abcdef0123","userName":"bridge","channelName":"bridge","serverName":"irc.chat.twitch.tv","serverPort":6697}
   ```
   `userName`/`channelName` = `bridge` so the synthesized command sender (`RespondToCommand("bridge", …)`)
   gets module access. Validators: username `^(#)?[a-z0-9][a-z0-9_]{2,24}$`, token `^oauth:[a-z0-9]{30}$`.

## Run / connect

- **Loading a new DLL requires fully quitting & relaunching KTANE** — Connect/Disconnect does NOT
  reload the assembly (it's in memory from process start).
- The bridge listens on **`127.0.0.1:8765`** (override with env `BOMBENCH_BRIDGE_PORT` on the game
  process). It is started **only** by pressing **Connect on the in-game "IRC Connection Manager"
  holdable** (`IRCConnectionManagerHoldable.cs:44` → `IRCConnection.Connect()`); there is no
  startup auto-connect. On success the holdable/`Player.log` shows
  `[Bridge] Listener started; waiting for the harness to connect.`
- The game log (our "ktane.log") is `~/.config/unity3d/Steel Crate Games/Keep Talking and Nobody Explodes/Player.log`.
- Detect the listener **without consuming its connection**: `ss -Htln | grep '127.0.0.1:8765 '`
  (do NOT TCP-connect to probe — the bridge serves one client at a time).

## What live testing confirmed (✅)

Against real bombs: mod loads, request/response framing both directions, `observe` (bomb + each
module), structured edgework (serial/batteries/indicators `{label,lit}`/ports), **leakage allowlist
exact** for bomb + Wires/Button/Keypad, module-id mapping, **timer freeze + resume**
(`SetRateModifier(0/1)`), `act` **success** and **rejected** (with the solver's real rejection text
captured via the added `IRCConnection.OnBridgeChat` event), and the C6 reconciler emitting
out-of-band `strike` events. Keypad symbols come through as the rendered Unicode glyphs (what's
drawn on the keys).

## Fixes found live — branch `bridge-partD-fix` (NOT merged)

Each was a real bug the headless build + reviews missed:
1. `0d6e9f9c` — **module-id map only built in the ctor** (mod startup, no bomb) → `modules: []`.
   Now refreshed lazily from the live module list (`EnsureIds`).
2. `d2e23998` — **fragile single-accept + pump stalls**: `ReadLoop` now re-accepts (the harness can
   reconnect without re-pressing Connect; also unblocks the multi-test suite); `SendToBridge` drops
   a dead writer instead of throwing; reconciliation can't throw out of `Update` (guarded; `Bombs`
   is null in PostGameState).
3. `e3629cbc` — **duplicate `module_solved`**: the act path and the C6 reconciler both emitted it.
   Now reconciliation is suppressed while a request is in flight, and the baseline is taken after
   the act coroutine completes. (Confirmed: wires not re-emitted.)
4. `84fb6614` — **THE OPEN ONE.** When an `act` solves the *last* module, KTANE clears
   `TwitchGame.Bombs` synchronously (defused) before the act handler reads post-state, so
   `Strikes`/`Phase` threw `IndexOutOfRange`, the act response never sent (harness timeout), and
   `bomb_defused` was never emitted. Fix: `UnityBombView` survives teardown — retains module refs,
   caches strikes, and infers `defused`/`exploded` from held module refs when `Bombs` is empty.
   **Built + swapped into the mod, but the in-game re-test was interrupted.**

## NEXT STEPS

1. **Reconciliation** (see the "Reconciliation" section above): prune the stale worktree,
   fast-forward `bridge-partD-fix` → `bridge-partD-fix-live`, merge to master, restore the stash.
   The installed DLL is already `58166985`, so no rebuild is needed for the merge itself.
2. **Widen the live suite beyond Wires.** `test_live_bridge.py` uses all-Wires bombs because the
   deterministic solver only covers Wires. To exercise Button/Keypad live, add solvers or drive
   those via a human/scripted step. `_solution_from_log` remains unworkable for vanilla (Player.log
   has no answers) — keep deterministic solvers or use DMG seeded/known missions.
3. **Back in the Python harness:** wire a real run end-to-end against the live bridge (the
   orchestrator now calls `start_mission` first), then the manual-PDF + real-LLM smoke tests.

## Wires solver (deterministic — used in place of log-derived solutions)

Reproduce the live-defuse probe with this + `GameClient`. `wires` = observed color list (1-based
cut index returned); `serial_odd` = `int(serial[-1]) % 2 == 1`.

```python
def cut_index(wires, serial_odd):
    n = len(wires)
    last = lambda c: max(i for i, w in enumerate(wires) if w == c) + 1
    cnt = lambda c: wires.count(c)
    if n == 3:
        if cnt("red") == 0: return 2
        if wires[-1] == "white": return 3
        if cnt("blue") > 1: return last("blue")
        return 3
    if n == 4:
        if cnt("red") > 1 and serial_odd: return last("red")
        if wires[-1] == "yellow" and cnt("red") == 0: return 1
        if cnt("blue") == 1: return 1
        if cnt("yellow") > 1: return 4
        return 2
    if n == 5:
        if wires[-1] == "black" and serial_odd: return 4
        if cnt("red") == 1 and cnt("yellow") > 1: return 1
        if cnt("black") == 0: return 2
        return 1
    if n == 6:
        if cnt("yellow") == 0 and serial_odd: return 3
        if cnt("yellow") == 1 and cnt("white") > 1: return 4
        if cnt("red") == 0: return 6
        return 4
    raise ValueError(n)
```

## Open robustness notes (non-blocking)

- Reconnect after a dropped client now works (re-accept loop), but a clean *game-side* `Disconnect`
  during an active bomb still logs benign socket-shutdown noise — acceptable for v1; the spec's
  `aborted` path is the intended drop handling.
- C6 out-of-band lifecycle events are polled state-deltas, not TP notification hooks (fine for v1's
  turn-based bombs). An out-of-band *defuse* (human solves the last module) can be missed because
  the game clears `Bombs` on the same frame — but the harness always solves the last module via
  `act`, where the act path emits `bomb_defused` directly (that is what step 1 above verifies).
