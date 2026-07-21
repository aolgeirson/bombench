"""Live bridge test suite against the real KTANE + bridge mod (skipped by default).

Gated on BOMBENCH_LIVE_BRIDGE=1. These exercise the real C# bridge (listening
on 127.0.0.1:8765, override with BOMBENCH_BRIDGE_PORT) against a running game.
Without the env var every test is skipped; the suite stays green.
"""
import importlib.util
import os
from pathlib import Path

import pytest

from bombench.game_client import GameClient

_PROBE_PATH = Path(__file__).resolve().parent.parent / "scripts" / "probe_bomb_defused.py"
_spec = importlib.util.spec_from_file_location("_probe_bomb_defused", _PROBE_PATH)
_probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_probe)
cut_index = _probe.cut_index


@pytest.fixture
def bridge():
    if os.environ.get("BOMBENCH_LIVE_BRIDGE") != "1":
        pytest.skip("set BOMBENCH_LIVE_BRIDGE=1 to run live bridge tests")
    port = int(os.environ.get("BOMBENCH_BRIDGE_PORT", "8765"))
    client = GameClient("127.0.0.1", port)
    yield client
    client.close()


def test_wires_final_solve_emits_bomb_defused(bridge):
    """Part D re-test (HANDOFF NEXT STEPS 1): a Wires final-solve via the act
    path must emit result:success + module_solved + bomb_defused.

    Prerequisite (human setup): a 3-module Freeplay bomb with Wires as the
    last unsolved module. A human solves the two non-Wires modules first
    (Freeplay is min-3-modules and random vanilla, so a 1-module Wires bomb
    is not available). The harness then cuts the Wires last so the act path
    is the final solve. This is the open verification for bridge-partD-fix
    commit 84fb6614.
    """
    bomb = bridge.observe()
    serial = bomb["serial"]
    serial_odd = int(serial[-1]) % 2 == 1

    wires_modules = [m for m in bomb["modules"]
                     if m["type"] == "wires" and not m["solved"]]
    assert len(wires_modules) == 1, wires_modules
    module_id = wires_modules[0]["id"]

    wires = bridge.observe(module_id=module_id)["wires"]
    idx = cut_index(wires, serial_odd)

    bridge.set_timer(True)
    result = bridge.act(module_id, f"cut {idx}")
    bridge.set_timer(False)
    events = bridge.pop_events()

    assert result["result"] == "success", result
    assert result["bomb"] == "defused", result
    assert any(e.event == "module_solved"
               and e.data.get("module_id") == module_id for e in events)
    assert any(e.event == "bomb_defused" for e in events)


def _cut_wires_module(bridge, module_id, serial_odd):
    """Solve one Wires module via the deterministic solver; return the act result."""
    wires = bridge.observe(module_id=module_id)["wires"]
    idx = cut_index(wires, serial_odd)
    bridge.set_timer(True)
    result = bridge.act(module_id, f"cut {idx}")
    bridge.set_timer(False)
    return result


def test_start_mission_1_wires_defuses(bridge):
    """DMG launch end-to-end: start_mission spawns a 1*Wires bomb, the deterministic
    solver cuts it, and the final solve emits success + module_solved + bomb_defused."""
    bridge.start_mission("1*Wires")
    bomb = bridge.observe()
    assert bomb["state"] == "active", bomb
    wires_mods = [m for m in bomb["modules"] if m["type"] == "wires"]
    assert len(wires_mods) == 1, bomb["modules"]

    serial_odd = int(bomb["serial"][-1]) % 2 == 1
    result = _cut_wires_module(bridge, wires_mods[0]["id"], serial_odd)
    events = [e.event for e in bridge.pop_events()]

    assert result["result"] == "success" and result["bomb"] == "defused", result
    assert "module_solved" in events and "bomb_defused" in events, events


def test_start_mission_multi_module_defuses(bridge):
    """A multi-module DMG bomb (3*Wires) solves per-module by id; the last solve
    defuses. Uses all-Wires so the deterministic solver covers every module."""
    bridge.start_mission("3*Wires")
    bomb = bridge.observe()
    assert bomb["state"] == "active", bomb
    wires_mods = [m for m in bomb["modules"] if m["type"] == "wires"]
    assert len(wires_mods) == 3, bomb["modules"]

    serial_odd = int(bomb["serial"][-1]) % 2 == 1
    last = None
    for m in wires_mods:
        last = _cut_wires_module(bridge, m["id"], serial_odd)
    events = [e.event for e in bridge.pop_events()]

    assert last["bomb"] == "defused", last
    assert events.count("module_solved") == 3, events
    assert "bomb_defused" in events, events


def test_observe_leakage_allowlist_live(bridge):
    pytest.skip("B3")
