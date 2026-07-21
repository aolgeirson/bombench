"""Infrastructure failures: abort the run unscored, never scored as agent failure."""
from __future__ import annotations


class InfrastructureError(Exception):
    """Base for failures that abort a run unscored (bridge loss, persistent LLM API failure)."""
