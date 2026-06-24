# Bridge Mod — Build & Live-Validation Handoff

State of the C# bridge mod (`KtaneTwitchPlays/`) and how to resume Part D (live in-game
validation). Companion to the spec/plan under `docs/superpowers/`.

## TL;DR status

- **Part B (POCO core)** and **Part C (Unity adapter)** are done and on `KtaneTwitchPlays`
  master (`1d4deaf2`). The whole net35 assembly compiles headlessly; `dotnet test BridgeCore.Tests` → 21 green.
- **Part D (live)** is IN PROGRESS. The bridge has been driven against the real running game
  and the core is validated. Four fixes found during live testing live on branch
  **`bridge-partD-fix`** (4 commits ahead of master, **not merged**). The last fix
  (`bomb_defused` on the final-module solve) is built + installed but its in-game re-test was
  interrupted — that is the one remaining check before merging.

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

1. **Re-verify the teardown fix (`84fb6614`) → `bomb_defused`.** Relaunch KTANE (loads the current
   DLL), start a 3-module Freeplay bomb that includes a **Wires** module, Connect. A human solves
   the two non-Wires modules; the harness cuts the Wires last (so the *act path* is the final
   solve) and should receive `result:success` + a single `module_solved` + `bomb_defused`.
   Freeplay is min-3-modules and random vanilla, so a 1-module Wires bomb isn't available — hence
   the human-solves-the-rest split. The probe used during the session is reproducible from the
   Wires solver below + `tests/scripted_player.py`.
2. **Merge `bridge-partD-fix` into `KtaneTwitchPlays` master** once (1) passes:
   `cd KtaneTwitchPlays && git checkout master && git merge --ff-only bridge-partD-fix`, rebuild,
   re-swap the DLL.
3. **DMG `start_mission`** (deferred by choice): install Dynamic Mission Generator from the
   Workshop, then validate `MissionLauncher` (it drives the DMG page UI via `PageNavigation`
   reflection — confirm page navigation works live). With DMG, a `1*Wires`-style mission gives a
   fully bridge-solvable bomb and enables the full **`tests/test_live_bridge.py`** suite end-to-end.
4. **`_solution_from_log` is unworkable for vanilla** (Player.log has no answers). Either keep
   deterministic solvers in the live harness, or use DMG seeded/known missions. Update the
   live-suite test accordingly.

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
