"""Dependency-injected OCR abstraction. No provider or credentials are bundled."""
from __future__ import annotations

from typing import Protocol

from .schemas import Observation, VisualInput


class OCRClient(Protocol):
    def recognize(self, image: VisualInput, *, question: str, target_hint: str | None = None) -> Observation:
        """Return recognized text/value, normalized line/word box and confidence."""
        ...


class NullOCRClient:
    """Explicit unavailable implementation used for deterministic offline operation."""

    def recognize(self, image: VisualInput, *, question: str, target_hint: str | None = None) -> Observation:
        raise RuntimeError("OCR client is not configured")
