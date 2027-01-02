"""Session Manager enforcing docs/INTERFACES.md contracts, 1-byte budget, and physical isolation."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from communication.budget import (
    OverBudgetError,
    VisualBudgetLedger,
    VoiceTrafficLedger,
    measure_metadata_bytes,
    utc_now_iso,
)
from communication.cache import CachedPatch, VisualPatchCache
from communication.gateway import ExternalModelGateway
from communication.schemas import (
    BudgetTopupRequest,
    CreateSessionRequest,
    FinalReveal,
    HotspotObject,
    RegionCropObject,
    RegionPacket,
    RegionRequest,
    RevealRequest,
    SessionInit,
    SpeechOutputObject,
    SummaryMetricsObject,
    ThumbnailObject,
    TraditionalBaselineObject,
    VoiceTranscript,
)
from sender.vault import RawImageVault


def _covered_by_patches(box, patches: list[RegionPacket]) -> bool:
    """Within each vertical strip, the union of active y intervals must span the box."""
    left, top, right, bottom = box
    regions = sorted((y1, y2, x1, x2) for p in patches
                     for x1, y1, x2, y2 in [p.bbox_norm]
                     if x1 < right and x2 > left and y1 < bottom and y2 > top)
    edges = {left, right}
    for _, _, x1, x2 in regions:
        edges.update((max(left, x1), min(right, x2)))
    xs = sorted(edges)
    for start, stop in zip(xs, xs[1:]):
        covered = top
        for y1, y2, x1, x2 in regions:
            if x1 <= start and stop <= x2:
                if y1 > covered:
                    break
                covered = max(covered, y2)
        if covered < bottom:
            return False
    return True


@dataclass
class SessionRecord:
    session_id: str
    scene_id: str
    scene_type: str
    scene_name: str
    control_mode: str
    voice_mode: str
    smart_sender_enabled: bool
    budget_ledger: VisualBudgetLedger
    voice_ledger: VoiceTrafficLedger
    patch_cache: VisualPatchCache
    created_at: str
    started_monotonic: float
    experiment: bool = False
    speaking: set = field(default_factory=set)
    explorer: Any = None
    requester: Any = None
    pending_answer: RevealRequest | None = None
    pending_question: tuple | None = None
    confirmations: set = field(default_factory=set)
    init_payload: SessionInit | None = None
    transcripts: list[VoiceTranscript] = field(default_factory=list)
    steps: list[RegionPacket] = field(default_factory=list)
    reveal_payload: FinalReveal | None = None
    status: str = "active"  # active | revealed


class SessionManager:
    def __init__(self, vault: RawImageVault, gateway: ExternalModelGateway) -> None:
        self.vault = vault
        self.gateway = gateway
        self._sessions: dict[str, SessionRecord] = {}

    def get_session(self, session_id: str) -> SessionRecord:
        if session_id not in self._sessions:
            raise KeyError(f"Unknown session_id: {session_id}")
        return self._sessions[session_id]

    def create_session(self, req: CreateSessionRequest) -> SessionInit:
        if req.budget_bytes > 10240 and not req.experiment:
            raise ValueError("formal budget exceeds 10240")
        summary = self.vault.get_scene_summary(req.scene_id)
        session_id = f"sess_{uuid.uuid4().hex[:10]}"
        created_at = utc_now_iso()

        ledger = VisualBudgetLedger(budget_bytes=req.budget_bytes, experiment=req.experiment)
        voice_ledger = VoiceTrafficLedger()
        cache = VisualPatchCache()

        # 1) ~1.2KB global thumbnail (immediately deducted from visual budget).
        # Under tight budgets (<= 2KB), scale thumbnail down dynamically so at least
        # one local crop + packet metadata still fits without immediate exhaustion.
        thumb_budget_cap = (
            max(256, int(req.budget_bytes * 0.36))
            if req.budget_bytes <= 2048
            else req.budget_bytes - 96
        )
        max_thumb_img = max(256, min(req.thumbnail_target_bytes, thumb_budget_cap))
        thumb_enc = self.vault.get_thumbnail(
            req.scene_id,
            target_max_bytes=max_thumb_img,
            fmt=req.thumbnail_format,
        )
        thumb_meta = {"t": "thumb", "f": thumb_enc.format, "w": thumb_enc.width, "h": thumb_enc.height}
        thumb_meta_bytes = measure_metadata_bytes(thumb_meta)
        ledger.charge(
            entry_type="thumbnail",
            encoded_bytes=thumb_enc.encoded_bytes,
            meta_bytes=thumb_meta_bytes,
            note="Initial low-res global thumbnail",
            count_as_request=False,
        )

        # 2) Optional Phase-2 smart sender candidate hotspots (metadata metered!)
        hotspots: list[HotspotObject] = []
        if req.smart_sender_enabled:
            cands = self.vault.detect_hotspots(req.scene_id, max_candidates=5)
            cand_dicts = [c.to_dict() for c in cands]
            hs_meta_bytes = measure_metadata_bytes({"hotspots": cand_dicts})
            if ledger.can_afford(hs_meta_bytes):
                ledger.charge(
                    entry_type="hotspots",
                    encoded_bytes=0,
                    meta_bytes=hs_meta_bytes,
                    note=f"Phase-2 smart sender {len(cands)} hotspot candidates",
                    count_as_request=False,
                )
                hotspots = [HotspotObject(**d) for d in cand_dicts]

        # 3) Group A traditional 10KB baseline (for frontend left-side visual comparison only)
        baseline_enc = self.vault.encode_traditional_baseline(
            req.scene_id, budget_bytes=req.budget_bytes, fmt="jpeg"
        )

        snap = ledger.snapshot()
        init_payload = SessionInit(
            session_id=session_id,
            scene_type=summary.scene_type,
            control_mode=req.control_mode,
            budget_bytes=snap.budget_bytes,
            used_bytes=snap.used_bytes,
            remaining_bytes=snap.remaining_bytes,
            aspect_ratio=round(summary.width / float(summary.height), 4),
            thumbnail=ThumbnailObject(
                format=thumb_enc.format,
                data_base64=thumb_enc.data_base64,
                encoded_bytes=thumb_enc.encoded_bytes,
                meta_bytes=thumb_meta_bytes,
            ),
            traditional_baseline_10kb=TraditionalBaselineObject(
                format=baseline_enc.format,
                data_base64=baseline_enc.data_base64,
                encoded_bytes=baseline_enc.encoded_bytes,
            ),
            hotspots=hotspots,
        )

        self._sessions[session_id] = SessionRecord(
            experiment=req.experiment,
            session_id=session_id,
            scene_id=summary.scene_id,
            scene_type=summary.scene_type,
            scene_name=summary.scene_name,
            control_mode=req.control_mode,
            voice_mode=req.voice_mode,
            smart_sender_enabled=req.smart_sender_enabled,
            budget_ledger=ledger,
            voice_ledger=voice_ledger,
            patch_cache=cache,
            created_at=created_at,
            started_monotonic=time.perf_counter(),
            init_payload=init_payload,
        )
        return init_payload

    def request_region(self, session_id: str, req: RegionRequest) -> RegionPacket:
        rec = self.get_session(session_id)

        if rec.status != "active":
            raise ValueError("session frozen")

        def reject(reason):
            snap = rec.budget_ledger.snapshot()
            return RegionPacket(session_id=session_id, round_index=req.round_index, accepted=False,
                                reject_reason=reason, bbox_norm=req.bbox_norm,
                                used_bytes=snap.used_bytes, remaining_bytes=snap.remaining_bytes)
        if req.session_id and req.session_id != session_id:
            return reject("wrong session")
        if rec.control_mode == "copilot":
            if not req.copilot_confirmed or req.round_index in rec.confirmations:
                return reject("confirmation required")
            rec.confirmations.add(req.round_index)
        # 1) Cache lookup -> 0-byte visual memory reuse!
        cached = rec.patch_cache.lookup(
            bbox_norm=req.bbox_norm,
            fmt=req.format,
            visual_mode=req.visual_mode,
            requested_max_bytes=req.max_bytes, quality_hint=req.quality_hint,
        )
        if cached is not None:
            rec.budget_ledger.record_cache_hit(note=f"Reused round {cached.round_index} bbox={req.bbox_norm}")
            snap = rec.budget_ledger.snapshot()
            pkt = RegionPacket(
                session_id=session_id,
                round_index=req.round_index,
                accepted=True,
                reject_reason=None,
                cache_hit=True,
                cache_round=cached.round_index,
                patch_id=cached.patch_id, quality_hint=cached.quality_hint,
                bbox_norm=list(cached.bbox_norm),
                crop=RegionCropObject(
                    format=cached.format,  # type: ignore[arg-type]
                    visual_mode=cached.visual_mode,  # type: ignore[arg-type]
                    data_base64="",
                    encoded_bytes=0,
                    meta_bytes=0,
                ),
                used_bytes=snap.used_bytes,
                remaining_bytes=snap.remaining_bytes,
            )
            rec.steps.append(pkt)
            return pkt

        # 2) Crop & encode in isolated Sender vault
        try:
            encoded = self.vault.crop_region(
                scene_id=rec.scene_id,
                bbox_norm=req.bbox_norm,
                max_bytes=req.max_bytes,
                quality_hint=req.quality_hint,
                visual_mode=req.visual_mode,
                fmt=req.format,
            )
        except ValueError:
            return reject("encoding exceeds max_bytes")
        if encoded.encoded_bytes > req.max_bytes:
            return reject("encoding exceeds max_bytes")
        patch_id = str(len(rec.steps) + 1)
        wire_meta = {"id": patch_id, "q": req.quality_hint, "r": req.round_index, "b": req.bbox_norm, "f": encoded.format, "m": encoded.visual_mode}
        meta_bytes = measure_metadata_bytes(wire_meta)

        # 3) Atomic 1-byte budget deduction / hard over-budget rejection
        try:
            rec.budget_ledger.charge(
                entry_type="region_patch",
                encoded_bytes=encoded.encoded_bytes,
                meta_bytes=meta_bytes,
                note=req.reason or f"round {req.round_index} bbox={req.bbox_norm}",
                count_as_request=True,
            )
        except OverBudgetError as err:
            snap = rec.budget_ledger.snapshot()
            pkt = RegionPacket(
                session_id=session_id,
                round_index=req.round_index,
                accepted=False,
                reject_reason=(
                    f"超出视觉预算硬上限：本次需 {err.requested_bytes}B，"
                    f"剩余 {err.remaining_bytes}B（差额 {err.shortfall_bytes}B）"
                ),
                cache_hit=False,
                bbox_norm=req.bbox_norm,
                crop=None,
                used_bytes=snap.used_bytes,
                remaining_bytes=snap.remaining_bytes,
                suggested_topup_bytes=max(512, err.shortfall_bytes + 256),
            )
            rec.steps.append(pkt)
            return pkt

        # 4) Cache accepted patch and return RegionPacket
        rec.patch_cache.store(
            CachedPatch(
                patch_id=patch_id, quality_hint=req.quality_hint,
                round_index=req.round_index,
                bbox_norm=(req.bbox_norm[0], req.bbox_norm[1], req.bbox_norm[2], req.bbox_norm[3]),
                format=encoded.format,
                visual_mode=encoded.visual_mode,
                max_bytes=req.max_bytes,
                data_base64=encoded.data_base64,
            )
        )
        snap = rec.budget_ledger.snapshot()
        pkt = RegionPacket(
            session_id=session_id,
            round_index=req.round_index,
            accepted=True,
            reject_reason=None,
            cache_hit=False,
            patch_id=patch_id, quality_hint=req.quality_hint,
            bbox_norm=req.bbox_norm,
            crop=RegionCropObject(
                format=encoded.format,
                visual_mode=encoded.visual_mode,
                data_base64=encoded.data_base64,
                encoded_bytes=encoded.encoded_bytes,
                meta_bytes=meta_bytes,
            ),
            used_bytes=snap.used_bytes,
            remaining_bytes=snap.remaining_bytes,
        )
        rec.steps.append(pkt)
        return pkt

    def topup_budget(self, session_id: str, req: BudgetTopupRequest) -> dict[str, int]:
        rec = self.get_session(session_id)
        if rec.status != "active" or not rec.experiment:
            raise ValueError("topup requires active experiment")
        return rec.budget_ledger.topup(
            additional_bytes=req.additional_bytes,
            confirmed_by=req.confirmed_by,
            note=req.reason,
        ).to_dict()

    async def handle_voice_transcribe(
        self,
        session_id: str,
        audio_base64: str | None = None,
        mime_type: str = "audio/webm",
        audio_duration_ms: int = 0,
        text_fallback: str | None = None,
        user_edited: bool = False,
        pointer_hint: list[float] | None = None,
        input_source: str = "text",
    ) -> VoiceTranscript:
        rec = self.get_session(session_id)
        if rec.status != "active":
            raise ValueError("session frozen")
        res = await self.gateway.transcribe(
            audio_base64=audio_base64,
            mime_type=mime_type,
            text_fallback=text_fallback,
        )
        if rec.status != "active":
            raise ValueError("session frozen")
        intent = self.gateway.classify_intent(
            res["text"],
            session_state={"control_mode": rec.control_mode, "budget": rec.budget_ledger.snapshot().to_dict()},
        )
        # Strictly separated from 10KB visual budget!
        if not audio_base64 and input_source not in ("manual", "text", "browser_asr"):
            raise ValueError("Invalid input source")
        if audio_base64 and res["asr_latency_ms"] is not None:
            rec.voice_ledger.record_asr(audio_bytes=int(res["audio_bytes"]), latency_ms=int(res["asr_latency_ms"]))
        vt = VoiceTranscript(
            session_id=session_id,
            is_final=True,
            text=res["text"],
            raw_asr_text=res["raw_asr_text"],
            confidence=res["confidence"] if audio_base64 else None,
            hotword_corrected=bool(res["hotword_corrected"]),
            audio_duration_ms=audio_duration_ms if audio_base64 else 0,
            asr_latency_ms=res["asr_latency_ms"] if audio_base64 else None,
            input_source="audio_asr" if audio_base64 else input_source,
            user_edited=user_edited or (not audio_base64 and input_source != "browser_asr"),
            pointer_hint=pointer_hint,
            intent_type=intent,  # type: ignore[arg-type]
        )
        rec.transcripts.append(vt)
        return vt

    async def handle_voice_speak(
        self,
        session_id: str,
        text: str,
        voice_mode: str | None = None,
        normalize: bool = True,
    ) -> dict[str, Any]:
        rec = self.get_session(session_id)
        if rec.status != "active":
            raise ValueError("session frozen")
        return await self._speak(rec, text, voice_mode, normalize)

    def interrupt(self, session_id):
        rec = self.get_session(session_id)
        pending = tuple(rec.speaking)
        rec.speaking.clear()
        for task in pending:
            task.cancel()
        return bool(pending)

    async def _speak(self, rec, text, voice_mode, normalize):
        task = asyncio.create_task(self.gateway.synthesize(
            text=text, voice_mode=voice_mode or rec.voice_mode, normalize=normalize))
        rec.speaking.add(task)
        try:
            res = await task
            if task.cancelling() or task not in rec.speaking:
                raise asyncio.CancelledError
        except asyncio.CancelledError:
            res = dict(audio_bytes=0, audio_base64=None, ttfa_ms=None, spoken_script="", provider="cancelled")
        finally:
            rec.speaking.discard(task)
        if not res.get("audio_base64"):
            res["ttfa_ms"] = None
        rec.voice_ledger.record_tts(audio_bytes=int(res["audio_bytes"]), ttfa_ms=res["ttfa_ms"])
        return res

    async def finalize_and_reveal(self, session_id: str, req: RevealRequest) -> FinalReveal:
        rec = self.get_session(session_id)
        snap = rec.budget_ledger.snapshot()
        if rec.status != "active":
            raise ValueError("session frozen")
        accepted = [p for p in rec.steps if p.accepted and not p.cache_hit]
        if req.status == "answered":
            if req.abstained or not req.answer_text.strip() or not accepted:
                raise ValueError("answer requires accepted evidence")
            if req.evidence_bbox_norm is None:
                req.evidence_bbox_norm = accepted[-1].bbox_norm
            box = req.evidence_bbox_norm
            if len(box) != 4 or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
                raise ValueError("invalid evidence")
            if not _covered_by_patches(box, accepted):
                raise ValueError("evidence outside accepted regions")
        elif req.evidence_bbox_norm is not None or not req.abstained or not (req.abstention_reason or "").strip():
            raise ValueError("abstention requires reason")
        rec.status = "finalizing"
        self.interrupt(session_id)
        used_kb = round(snap.used_bytes / 1024.0, 2)
        rem_kb = round(snap.remaining_bytes / 1024.0, 2)

        if req.spoken_script:
            spoken = self.gateway.normalize_spoken_text(req.spoken_script)
        elif req.abstained:
            spoken = (
                f"当前已获取的视觉证据不足，无法确认答案。原因：{req.abstention_reason or '细节不足或预算耗尽'}。"
                f"本次共消耗 {used_kb}KB 视觉流量。"
            )
        else:
            spoken = self.gateway.normalize_spoken_text(
                f"{req.answer_text}。本次探索共消耗 {used_kb}KB 视觉流量，剩余预算 {rem_kb}KB。"
            )

        try:
            tts_res = await self._speak(rec, spoken, None, False)
        except Exception:
            tts_res = {"audio_base64": None, "ttfa_ms": None, "spoken_script": ""}


        # The session has an exclusive terminal reservation. No further billing is allowed.
        gt_enc = self.vault.export_ground_truth_for_reveal(
            scene_id=rec.scene_id,
            reveal_authorized=(rec.status == "finalizing"),
        )
        total_ms = max(1, int((time.perf_counter() - rec.started_monotonic) * 1000))

        reveal = FinalReveal(
            session_id=session_id,
            status=req.status,
            answer_text=req.answer_text,
            evidence_bbox_norm=req.evidence_bbox_norm,
            confidence=req.confidence,
            abstained=req.abstained,
            speech_output=SpeechOutputObject(
                spoken_script=tts_res["spoken_script"],
                audio_base64=tts_res["audio_base64"],
                ttfa_ms=tts_res["ttfa_ms"],
            ),
            summary_metrics=SummaryMetricsObject(
                total_used_bytes=snap.used_bytes,
                remaining_bytes=snap.remaining_bytes,
                request_count=snap.request_count,
                total_latency_ms=total_ms,
            ),
            ground_truth_image_base64=gt_enc.data_base64,
        )
        rec.status = "revealed"
        rec.reveal_payload = reveal
        return reveal

    def get_session_state(self, session_id: str) -> dict[str, Any]:
        rec = self.get_session(session_id)
        return {
            "session_id": rec.session_id,
            "scene_id": rec.scene_id,
            "scene_type": rec.scene_type,
            "scene_name": rec.scene_name,
            "status": rec.status,
            "control_mode": rec.control_mode,
            "voice_mode": rec.voice_mode,
            "smart_sender_enabled": rec.smart_sender_enabled,
            "budget": rec.budget_ledger.snapshot().to_dict(),
            "voice_telemetry": rec.voice_ledger.snapshot().to_dict(),
            "transcript_count": len(rec.transcripts),
            "step_count": len(rec.steps),
            "created_at": rec.created_at,
        }

    def export_replay(self, session_id: str) -> dict[str, Any]:
        rec = self.get_session(session_id)
        return {
            "session_id": rec.session_id,
            "scene_id": rec.scene_id,
            "scene_type": rec.scene_type,
            "status": rec.status,
            "question_text": rec.transcripts[0].text if rec.transcripts else "",
            "session_init": rec.init_payload.model_dump() if rec.init_payload else None,
            "transcripts": [t.model_dump() for t in rec.transcripts],
            "steps": [p.model_dump() for p in rec.steps],
            "budget_ledger": [e.__dict__ for e in rec.budget_ledger.entries],
            "voice_telemetry": rec.voice_ledger.snapshot().to_dict(),
            "final_reveal": rec.reveal_payload.model_dump() if rec.reveal_payload else None,
        }
