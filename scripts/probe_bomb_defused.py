"""Probe for the Part D re-test: a Wires final-solve must emit bomb_defused.

Human setup (required before running):
  1. Launch KTANE (loads the current bridge DLL build).
  2. Start a 3-module Freeplay bomb that includes a Wires module.
     (Freeplay is min-3-modules and random vanilla, so a 1-module Wires bomb
     is not available -- hence the human-solves-the-rest split.)
  3. Press Connect on the in-game "IRC Connection Manager" holdable so the
     bridge is listening on 127.0.0.1:8765 (override with BOMBENCH_BRIDGE_PORT
     on the game process).
  4. A human solves the two non-Wires modules, leaving Wires as the last
     unsolved module. The harness then cuts the Wires last so the act path
     is the final solve.

This is the verification for the bridge-partD-fix commit 84fb6614 teardown
fix: when an `act` solves the last module, KTANE clears TwitchGame.Bombs
synchronously before the act handler reads post-state, so the fix makes
UnityBombView survive teardown (retain module refs, cache strikes, infer
defused when Bombs is empty) and emit bomb_defused. A pass here means
bridge-partD-fix can be merged to KtaneTwitchPlays master.

Usage:
  uv run python scripts/probe_bomb_defused.py
"""
from __future__ import annotations

import os
import sys

from bombench.game_client import GameClient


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


def main() -> int:
    host = "127.0.0.1"
    port = int(os.environ.get("BOMBENCH_BRIDGE_PORT", "8765"))
    client = GameClient(host, port)
    try:
        bomb = client.observe()
        serial = bomb["serial"]
        serial_odd = int(serial[-1]) % 2 == 1

        wires_modules = [m for m in bomb["modules"]
                         if m["type"] == "wires" and not m["solved"]]
        if len(wires_modules) != 1:
            print(f"FAIL: expected exactly one unsolved Wires module, got "
                  f"{wires_modules}")
            return 1
        module = wires_modules[0]
        module_id = module["id"]

        wires_obs = client.observe(module_id=module_id)
        wires = wires_obs["wires"]

        idx = cut_index(wires, serial_odd)

        client.set_timer(True)
        result = client.act(module_id, f"cut {idx}")
        client.set_timer(False)
        events = client.pop_events()

        print(f"serial        = {serial} (serial_odd={serial_odd})")
        print(f"wires         = {wires}")
        print(f"computed cut  = {idx}")
        print(f"act result    = {result}")
        print(f"events        = {[e.event for e in events]}")

        ok = True
        if result["result"] != "success":
            print(f"FAIL: result.result={result['result']!r}, expected 'success'")
            ok = False
        if result.get("bomb") != "defused":
            print(f"FAIL: result.bomb={result.get('bomb')!r}, expected 'defused'")
            ok = False
        if not any(e.event == "module_solved"
                   and e.data.get("module_id") == module_id for e in events):
            print(f"FAIL: no module_solved event for module {module_id}")
            ok = False
        if not any(e.event == "bomb_defused" for e in events):
            print("FAIL: no bomb_defused event")
            ok = False

        print("PASS" if ok else "FAIL")
        return 0 if ok else 1
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
