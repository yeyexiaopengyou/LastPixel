"""Perception orchestration over explicitly validated, permitted image inputs."""
from __future__ import annotations

from .evidence_fusion import fuse_observations
from .fallback import deterministic_fallback
from .ocr_client import OCRClient
from .schemas import Observation, PerceptionRequest, PerceptionResult, VisualInput
from .vlm_client import VLMClient


class PerceptionEngine:
    """Stable public entry point for internal Perception operations.

    Callers provide a validated VisualInput inside PerceptionRequest and receive
    an internal PerceptionResult. Use ``to_final_reveal`` for public protocol
    output; never serialize PerceptionResult directly.
    """

    def __init__(self, *, vlm_client: VLMClient | None = None, ocr_client: OCRClient | None = None):
        self._vlm = vlm_client
        self._ocr = ocr_client

    def perceive(self, request: PerceptionRequest) -> PerceptionResult:
        """Only inference entry point: validated request in, internal result out."""
        if not isinstance(request, PerceptionRequest):
            raise TypeError("request must be a validated PerceptionRequest")
        if not isinstance(request.visual, VisualInput):
            raise TypeError("request.visual must be a validated VisualInput")
        if self._vlm is None and self._ocr is None:
            return deterministic_fallback(request)
        vlm_result: Observation | None = None
        ocr_result: Observation | None = None
        vlm_failed = ocr_failed = False
        if self._vlm is not None:
            try:
                vlm_result = self._vlm.analyze(request.visual, question=request.question, target_hint=request.target_hint)
                if not isinstance(vlm_result, Observation):
                    raise TypeError("VLM client must return Observation")
            except Exception:
                vlm_failed = True
        if self._ocr is not None:
            try:
                ocr_result = self._ocr.recognize(request.visual, question=request.question, target_hint=request.target_hint)
                if not isinstance(ocr_result, Observation):
                    raise TypeError("OCR client must return Observation")
            except Exception:
                ocr_failed = True
        if vlm_result is None and ocr_result is None:
            return deterministic_fallback(request, reason="VLM 与 OCR 均不可用，无法从视觉数据确认答案")
        return fuse_observations(request, vlm_result, ocr_result, vlm_failed=vlm_failed, ocr_failed=ocr_failed)

    @staticmethod
    def to_final_reveal(
        result: PerceptionResult,
        *,
        memory_engine,
        session_id: str,
        used_bytes: int,
        remaining_bytes: int,
        request_count: int = 0,
        total_latency_ms: int = 0,
        audio_base64: str | None = None,
        ttfa_ms: int | None = None,
    ) -> dict | None:
        """Return a FinalReveal only for the documented answered status.

        Other internal outcomes remain internal until public refusal semantics are
        confirmed. Fusion has already mapped evidence bbox to frame coordinates.
        """
        if not isinstance(result, PerceptionResult):
            raise TypeError("result must be PerceptionResult")
        if result.status != "answered" or not result.answer_candidate or result.bbox_norm is None:
            return None
        status, abstained = "answered", False
        answer = result.answer_candidate
        evidence = result.bbox_norm
        return memory_engine.make_final_reveal(
            session_id=session_id,
            status=status,
            answer_text=answer,
            evidence_bbox_norm=evidence,
            confidence=result.confidence,
            abstained=abstained,
            used_bytes=used_bytes,
            remaining_bytes=remaining_bytes,
            request_count=request_count,
            total_latency_ms=total_latency_ms,
            audio_base64=audio_base64,
            ttfa_ms=ttfa_ms,
        )
