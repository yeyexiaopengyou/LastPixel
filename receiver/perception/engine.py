"""Perception orchestration over explicitly validated, permitted image inputs."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .evidence_fusion import fuse_observations
from .fallback import deterministic_fallback
from .indicator import confirm_indicator
from .ocr_client import OCRClient, RapidOCRClient
from .bbox_utils import bbox_iou, contains_bbox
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

    @property
    def vlm_client(self):
        """Injected VLM client (used by the optional grid locator)."""
        return self._vlm

    @classmethod
    def from_env(cls, env=None, *, env_file=None, verify: bool = True) -> "PerceptionEngine":
        """Build an engine with real VLM/OCR clients from the server-side .env."""
        from .bootstrap import build_perception_engine

        return build_perception_engine(env, env_file=env_file, verify=verify)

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

        def _run_vlm() -> tuple[Observation | None, bool]:
            try:
                res = self._vlm.analyze(request.visual, question=request.question, target_hint=request.target_hint)
                if not isinstance(res, Observation):
                    raise TypeError("VLM client must return Observation")
                return res, False
            except Exception:
                return None, True

        def _run_ocr() -> tuple[Observation | None, bool]:
            try:
                res = self._ocr.recognize(request.visual, question=request.question, target_hint=request.target_hint)
                if not isinstance(res, Observation):
                    raise TypeError("OCR client must return Observation")
                return res, False
            except Exception:
                return None, True

        if self._vlm is not None and self._ocr is not None:
            with ThreadPoolExecutor(max_workers=2) as pool:
                vlm_fut = pool.submit(_run_vlm)
                ocr_fut = pool.submit(_run_ocr)
                vlm_result, vlm_failed = vlm_fut.result()
                ocr_result, ocr_failed = ocr_fut.result()
        elif self._vlm is not None:
            vlm_result, vlm_failed = _run_vlm()
        elif self._ocr is not None:
            ocr_result, ocr_failed = _run_ocr()
        if vlm_result is None and ocr_result is None:
            return deterministic_fallback(request, reason="VLM 与 OCR 均不可用，无法从视觉数据确认答案")
        result = fuse_observations(request, vlm_result, ocr_result, vlm_failed=vlm_failed, ocr_failed=ocr_failed)
        if result.status != "answered" and "指示灯" in request.question:
            try:
                confirmed = confirm_indicator(request, vlm_result, ocr_result)
            except (ImportError, ValueError, OSError):
                confirmed = None
            if confirmed:
                return confirmed
        # A full-panel OCR ranking can select a neighbouring label. Never
        # override a conflict within the requested display or retry cloud OCR.
        if (result.status != "answered" and isinstance(self._ocr, RapidOCRClient)
                and vlm_result and vlm_result.answer and vlm_result.confidence >= .85
                and vlm_result.bbox_norm and ocr_result):
            vb, ob = vlm_result.bbox_norm, ocr_result.bbox_norm
            if not ob or bbox_iou(vb, ob) == 0:
                try:
                    local = self._ocr.read_region(request.visual, vb, request.question)
                    if (local.answer and local.bbox_norm and local.confidence >= .7
                            and (contains_bbox(vb, local.bbox_norm) or bbox_iou(vb, local.bbox_norm) >= .35)):
                        focused = fuse_observations(request, vlm_result, local)
                        if focused.status == "answered":
                            return focused
                except Exception:
                    # Optional local OCR may fail on very small crops.
                    return result
        return result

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
        """Return a public FinalReveal for every perception outcome.

        ``answered`` maps to a confirmed answer with its verified evidence box.
        Every other outcome (evidence gap, ambiguity, or a not-yet-confirmed
        candidate) maps to the honest-abstention shape: ``status="abstained"``,
        ``abstained=true``, refusal text and no evidence box. The gateway and
        frontend consume exactly this shape (RevealStatus/abstained banner).
        """
        if not isinstance(result, PerceptionResult):
            raise TypeError("result must be PerceptionResult")
        return memory_engine.make_final_reveal_from_perception(
            session_id=session_id,
            result=result,
            used_bytes=used_bytes,
            remaining_bytes=remaining_bytes,
            request_count=request_count,
            total_latency_ms=total_latency_ms,
            audio_base64=audio_base64,
            ttfa_ms=ttfa_ms,
        )
