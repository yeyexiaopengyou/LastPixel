"""LastPixel Communication Gateway (Role #3) — FastAPI + WebSocket, exact 1-byte ledger, visual cache, and model gateway."""

from communication.budget import (
    DEFAULT_BUDGET_BYTES,
    BudgetSnapshot,
    OverBudgetError,
    VisualBudgetLedger,
    VoiceTelemetrySnapshot,
    VoiceTrafficLedger,
    measure_metadata_bytes,
)
from communication.cache import CachedPatch, VisualPatchCache
from communication.config import GatewaySettings, load_settings

__all__ = [
    "DEFAULT_BUDGET_BYTES",
    "BudgetSnapshot",
    "CachedPatch",
    "GatewaySettings",
    "OverBudgetError",
    "VisualBudgetLedger",
    "VisualPatchCache",
    "VoiceTelemetrySnapshot",
    "VoiceTrafficLedger",
    "load_settings",
    "measure_metadata_bytes",
]
