"""Validated internal data structures; none are public JSON protocol models."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Literal, Mapping

from .bbox_utils import validate_bbox_norm

BBox = tuple[float, float, float, float]
PerceptionStatus = Literal["answered", "needs_refinement", "ambiguity", "insufficient_evidence"]


def _optional_text(value: str | None, name: str) -> None:
    if value is not None and not isinstance(value, str):
        raise TypeError(f"{name} must be a string or None")


def _confidence(value: float, name: str = "confidence") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or not 0 <= float(value) <= 1:
        raise ValueError(f"{name} must be finite and within [0, 1]")
    return float(value)


@dataclass(frozen=True)
class Observation:
    """One client result. bbox_norm is always relative to the submitted crop."""

    target: str | None = None
    answer: str | None = None
    text: str | None = None
    bbox_norm: BBox | None = None
    confidence: float = 0.0
    evidence_text: str | None = None
    alternatives: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in ("target", "answer", "text", "evidence_text"):
            _optional_text(getattr(self, name), name)
        if self.bbox_norm is not None:
            object.__setattr__(self, "bbox_norm", validate_bbox_norm(self.bbox_norm, name="Observation.bbox_norm"))
        object.__setattr__(self, "confidence", _confidence(self.confidence))
        if isinstance(self.alternatives, (str, bytes)) or not all(isinstance(v, str) for v in self.alternatives):
            raise TypeError("alternatives must be a sequence of strings")
        object.__setattr__(self, "alternatives", tuple(self.alternatives))


@dataclass(frozen=True)
class PerceptionResult:
    """Internal perception outcome. Never serialize as a public FinalReveal."""

    status: PerceptionStatus
    target: str | None
    bbox_norm: BBox | None
    answer_candidate: str | None
    confidence: float
    evidence_text: str | None
    vlm: Observation | None = None
    ocr: Observation | None = None
    ambiguities: tuple[str, ...] = ()
    needs_refinement: bool = False
    fallback_used: bool = False

    def __post_init__(self) -> None:
        if self.status not in {"answered", "needs_refinement", "ambiguity", "insufficient_evidence"}:
            raise ValueError("unsupported internal perception status")
        for name in ("target", "answer_candidate", "evidence_text"):
            _optional_text(getattr(self, name), name)
        if self.bbox_norm is not None:
            object.__setattr__(self, "bbox_norm", validate_bbox_norm(self.bbox_norm, name="PerceptionResult.bbox_norm"))
        object.__setattr__(self, "confidence", _confidence(self.confidence))
        if self.vlm is not None and not isinstance(self.vlm, Observation):
            raise TypeError("vlm must be Observation or None")
        if self.ocr is not None and not isinstance(self.ocr, Observation):
            raise TypeError("ocr must be Observation or None")
        if not all(isinstance(v, str) for v in self.ambiguities):
            raise TypeError("ambiguities must contain strings")
        object.__setattr__(self, "ambiguities", tuple(self.ambiguities))

    def _debug_dict(self) -> dict[str, Any]:
        """Internal diagnostics only; this is not a public protocol serializer."""
        return {
            "_internal_type": "PerceptionResult",
            "status": self.status,
            "target": self.target,
            "bbox_norm": list(self.bbox_norm) if self.bbox_norm else None,
            "answer_candidate": self.answer_candidate,
            "confidence": self.confidence,
            "evidence_text": self.evidence_text,
            "needs_refinement": self.needs_refinement,
            "ambiguities": list(self.ambiguities),
            "fallback_used": self.fallback_used,
        }


@dataclass(frozen=True)
class VisualInput:
    """Validated image bytes and frame mapping for thumbnail or RegionPacket.crop."""

    image_bytes: bytes
    source: Literal["thumbnail", "region_crop"]
    frame_bbox_norm: BBox = (0.0, 0.0, 1.0, 1.0)
    mime_type: str | None = None
    width: int | None = None
    height: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.image_bytes, bytes) or not self.image_bytes:
            raise ValueError("image_bytes must be non-empty bytes")
        if self.source not in {"thumbnail", "region_crop"}:
            raise ValueError("source must be thumbnail or region_crop")
        object.__setattr__(self, "frame_bbox_norm", validate_bbox_norm(self.frame_bbox_norm, name="VisualInput.frame_bbox_norm"))
        if self.source == "thumbnail" and self.frame_bbox_norm != (0.0, 0.0, 1.0, 1.0):
            raise ValueError("thumbnail frame_bbox_norm must cover the full normalized frame")
        if self.mime_type is not None and self.mime_type not in {"image/jpeg", "image/png", "image/webp"}:
            raise ValueError("unsupported mime_type")
        for name in ("width", "height"):
            value = getattr(self, name)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
                raise ValueError(f"{name} must be a positive integer or None")


@dataclass(frozen=True)
class PerceptionRequest:
    question: str
    visual: VisualInput
    target_hint: str | None = None
    requested_attribute: str | None = None
    min_confidence: float = 0.85
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.question, str) or not self.question.strip():
            raise ValueError("question must be a non-empty string")
        if not isinstance(self.visual, VisualInput):
            raise TypeError("visual must be a validated VisualInput")
        _optional_text(self.target_hint, "target_hint")
        _optional_text(self.requested_attribute, "requested_attribute")
        object.__setattr__(self, "min_confidence", _confidence(self.min_confidence, "min_confidence"))
        if not isinstance(self.metadata, Mapping):
            raise TypeError("metadata must be a mapping")
        object.__setattr__(self, "metadata", dict(self.metadata))
