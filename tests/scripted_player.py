"""Scripted no-LLM agent: plays a known solution through the bridge protocol.

Removing the model means any failure is a code bug, not model ability — this is
why bridge correctness is gated on the scripted-player, not on an LLM. Run before
any benchmark batch.
"""
from __future__ import annotations

from bombench.game_client import GameClient


def play_solution(client: GameClient, solution: dict[int, list[str]]) -> str:
    """Execute each module's commands in order, mirroring the orchestrator's timer
    discipline (timer runs only during act). Returns the terminal bomb state once
    defused/exploded, else the last-seen state.
    """
    client.observe()
    state = "active"
    for module_id, commands in solution.items():
        client.observe(module_id)
        for command in commands:
            client.set_timer(True)
            result = client.act(module_id, command)
            client.set_timer(False)
            state = result["bomb"]
            if state in ("defused", "exploded"):
                return state
    return state
