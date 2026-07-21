"""Round loop: routes messages between agents, enforces caps, ends the session."""
from __future__ import annotations

from bombench.agents import DefuserAgent, ExpertAgent
from bombench.config import RunConfig
from bombench.errors import InfrastructureError
from bombench.events import EventLog
from bombench.game_client import GameClient


class Orchestrator:
    def __init__(self, game: GameClient, defuser: DefuserAgent, expert: ExpertAgent,
                 log: EventLog, config: RunConfig):
        self.game = game
        self.defuser = defuser
        self.expert = expert
        self.log = log
        self.config = config

    def run(self) -> str:
        round = 0
        try:
            # AI: launch the bomb from the DMG mission spec, then observe it.
            # The generated composition is logged (not an RNG seed) so a run is
            # reproducible from the event log alone.
            composition = self.game.start_mission(self.config.mission)["modules"]
            bomb = self.game.observe()
            self.log.emit("run_start", round=0, mission=self.config.mission,
                          modules=len(bomb["modules"]), composition=composition)
            self.game.set_timer(False)
            expert_message: str | None = None
            reason = "capped"
            for round in range(1, self.config.max_rounds + 1):
                outcome = self.defuser.take_turn(expert_message, round)
                for ev in self.game.pop_events():
                    self.log.emit("game_event", round=round, event=ev.event, **ev.data)
                if outcome.kind == "game_over":
                    reason = outcome.text  # "defused" | "exploded"
                    break
                if outcome.kind == "end_session":
                    reason = "end_session"
                    break
                if outcome.kind == "capped":
                    expert_message = None
                    continue
                # outcome.kind == "message"
                self.log.emit("message", round=round, sender="defuser", recipient="expert",
                              text=outcome.text)
                expert_message = self.expert.respond(outcome.text, round)
                self.log.emit("message", round=round, sender="expert", recipient="defuser",
                              text=expert_message)
        except InfrastructureError:
            self.log.emit("session_end", round=round, reason="aborted")
            return "aborted"
        self.log.emit("session_end", round=round, reason=reason)
        return reason
