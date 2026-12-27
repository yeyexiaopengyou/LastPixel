"""Deterministic decision engine for LastPixel receiver flows."""

from .engine import DecisionEngine, DecisionOutcome, DecisionStatus
from .intent_router import route_voice_intent
from .models import DecisionIntent, DecisionPlan, ValidationError

# SessionExplorer imports MemoryEngine, whose package imports decision.models.
# Export it lazily so importing receiver.memory first cannot create a cycle.
_EXPLORER_EXPORTS = ("SessionExplorer", "ExplorationOutcome", "SessionManagerRequester")


def __getattr__(name: str):
    if name in _EXPLORER_EXPORTS:
        from .explorer import ExplorationOutcome, SessionExplorer, SessionManagerRequester

        return {
            "SessionExplorer": SessionExplorer,
            "ExplorationOutcome": ExplorationOutcome,
            "SessionManagerRequester": SessionManagerRequester,
        }[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "DecisionEngine",
    "DecisionOutcome",
    "DecisionStatus",
    "DecisionIntent",
    "DecisionPlan",
    "ExplorationOutcome",
    "SessionExplorer",
    "SessionManagerRequester",
    "ValidationError",
    "route_voice_intent",
]
