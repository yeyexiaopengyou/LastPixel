"""Dependency-injected VLM abstraction. No provider or credentials are bundled."""
from __future__ import annotations

from typing import Protocol

from .schemas import Observation, VisualInput


class VLMClient(Protocol):
    def analyze(self, image: VisualInput, *, question: str, target_hint: str | None = None) -> Observation:
        """Return target, answer/text, normalized evidence box and confidence."""
        ...


class NullVLMClient:
    """Explicit unavailable implementation used for deterministic offline operation."""

    def analyze(self, image: VisualInput, *, question: str, target_hint: str | None = None) -> Observation:
        raise RuntimeError("VLM client is not configured")
