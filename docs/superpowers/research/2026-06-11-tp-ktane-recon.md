# Twitch Plays KTANE — Fork Recon (verified 2026-06-11)

Live-verified findings to inform the C# mod plan (bridge fork). All claims checked against
github.com/samfundev/KtaneTwitchPlays @ master unless noted.

## Repo status
- **samfundev/KtaneTwitchPlays** — MIT license, default branch `master`, last push 2026-04-14, not archived. Fork is viable.

## Architecture (key files)
- C# sources: `TwitchPlaysAssembly/Src/`.
- `Helpers/IRCConnection.cs` (~40 KB): concrete MonoBehaviour singleton (`IRCConnection.Instance`), raw TcpClient + BouncyCastle SSL to Twitch, regex PRIVMSG parsing, exposes `OnMessageReceived: Func<IRCMessage, IEnumerator>` and `SendMessage(...)`. **No interface** — called statically from ~50+ sites (`ComponentSolver.cs`, `UI/TwitchBomb.cs`, `UI/TwitchModule.cs`, `TwitchGame.cs`, `Commands/*.cs`).
- `TwitchPlaysService.cs`: entry point; subscribes `OnMessageReceived`.
- `TwitchGame.cs`: lifecycle; instantiates `UI/TwitchBomb` / `UI/TwitchModule`; routes via `CommandQueue`.
- `ComponentSolvers/ComponentSolver.cs` (49 KB): base class; subclasses implement `RespondToCommandInternal()` as Unity coroutine; chat output via yielded `"sendtochat..."` strings and direct `IRCConnection.SendMessage`.

## Recommended bridge insertion point
Modify `IRCConnection.cs` directly (minimum surface area):
1. Replace `ConnectToIRC()` with a local `TcpListener` (e.g. 127.0.0.1).
2. Replace the IRC read loop with newline-JSON reader that synthesizes `IRCMessage` structs (fill username; zero Twitch color/user-id tags) and calls `ReceiveMessage()`.
3. Pipe `SendMessage()` output as JSON to the socket.
4. Drop BouncyCastle/SSL/PING-PONG.
5. Keep `OnMessageReceived` + `SendMessage` signatures — downstream untouched.

## Vanilla solvers (`ComponentSolvers/Vanilla/`)
- `WireSetComponentSolver.cs` — `cut [N]`, 1-based.
- `ButtonComponentSolver.cs` — `tap`/`click`, `hold`, `release [digit]`; vanilla release polls `Module.Bomb.CurrentTimerFormatted.Contains(secondString)` then `DoInteractionEnd` — timing encapsulated as hoped.
- `KeypadComponentSolver.cs` — `press [N N N N]`, buttons addressed by **numbers 1–4** (regex `[1-4]`), not TL/TR/BL/BR.
- `ComponentSolvers/Helpers/ComponentSolverFactory.cs` maps `ComponentTypeEnum` → solver; modded modules via reflection.

## Observation APIs
- `KMBombInfo`/WidgetManager query keys (used by `TwitchBomb.FillEdgework()`): serial number, batteries per holder, indicators `{label, on}`, ports per plate, plus extended widgets (voltage, two-factor, day/time, rule seed).
- Direct state: `Bomb.GetTimer().TimeRemaining`, `Bomb.NumStrikes`, `NumStrikesToLose`, solvable/solved module ID lists.
- `!edgework` (Commands/BombCommands.cs) returns precomputed `bomb.EdgeworkText.text` — **ready-made edgework serializer**; per-module visible state still needs our own serializers.

## Mission + timer control
- Static missions: KMMission assets; TP `!run [name]`, `!runraw`, `!runrawseed [seed] [id]` (admin) — seeded launches exist.
- Dynamic Mission Generator (github.com/red031000/ktane-DynamicMissionGenerator): mission-from-text (`3*Wires time:10:00 5X`, `mode:zen`…); TP integrates via `DMGCommands.cs` reflection.
- Timer: `TimerComponent.SetRateModifier(float)` is **public** (Tweaks' BombWrapper.cs uses it); `SetRateModifier(0)` freezes the countdown. Zen mode uses negative rate (counts up) — not a freeze. Our pause = rate 0 around think-time, restore during actions.

## Toolchain
- `TwitchPlaysAssembly.csproj` targets **net35**; references game DLLs from `ktane_Data/Managed/` (local KTANE install required; DLLs not redistributable), KMFramework, Newtonsoft.Json v6, BouncyCastle 1.8.9 (droppable for local bridge).
- Two-phase build: DLL via MSBuild/Mono (works on Linux; csproj post-build handles non-Windows copy) + asset bundle via Unity 5.x editor with modkit (only needed if GameObjects change — leave untouched).
- Install: copy DLL into `[KTANE]/mods/Twitch Plays/`.

## Fork-plan threats
1. No transport abstraction — must edit `IRCConnection.cs` itself (contained, acceptable).
2. Solver execution is Unity-coroutine-bound — bridge must marshal inbound commands onto the main thread (queue, as IRCConnection already does).
3. net35 toolchain constraints; BouncyCastle removable.
4. Game DLLs needed to compile — build machine needs KTANE installed.
5. Asset bundle rebuild requires Unity editor — avoid changing GameObjects.
6. Synthesized `IRCMessage` must populate fields downstream handlers read (username mainly).
7. `EnableEdgeworkCommand` config gate — read `EdgeworkText.text` directly instead.

Full source list: see agent transcript 2026-06-11 (raw.githubusercontent.com URLs for IRCConnection, ComponentSolver, vanilla solvers, BombCommands, GlobalCommands, FreeplayCommands, DMGCommands, OtherModes, TwitchBomb, csproj, build wiki; Tweaks BombWrapper.cs; DMG README).
