"""Strict Pydantic models implementing the exact 5 contracts in docs/INTERFACES.md."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

ControlMode = Literal["autonomous", "copilot", "manual"]
VoiceMode = Literal["mute", "final_only", "full"]
ImageFormat = Literal["webp", "jpeg"]
VisualMode = Literal["color", "grayscale", "binary"]
RevealStatus = Literal["answered", "abstained", "budget_exhausted"]
IntentType = Literal["visual_qa", "spatial_copilot", "system_control", "unknown"]


class ThumbnailObject(BaseModel):
    format: ImageFormat
    data_base64: str
    encoded_bytes: int
    meta_bytes: int


class TraditionalBaselineObject(BaseModel):
    format: ImageFormat
    data_base64: str
    encoded_bytes: int


class HotspotObject(BaseModel):
    hotspot_id: str
    bbox_norm: list[float]
    score: float
    estimated_bytes: int
    hint: str


# ---------------------------------------------------------------------------
# 1. SessionInit (matches docs/INTERFACES.md 1:1)
# ---------------------------------------------------------------------------
class SessionInit(BaseModel):
    type: Literal["SessionInit"] = "SessionInit"
    session_id: str
    scene_type: str
    control_mode: ControlMode
    budget_bytes: int
    used_bytes: int
    remaining_bytes: int
    aspect_ratio: float
    thumbnail: ThumbnailObject
    traditional_baseline_10kb: TraditionalBaselineObject
    hotspots: list[HotspotObject] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 2. VoiceTranscript (matches docs/INTERFACES.md 1:1)
# ---------------------------------------------------------------------------
class VoiceTranscript(BaseModel):
    type: Literal["VoiceTranscript"] = "VoiceTranscript"
    session_id: str
    is_final: bool = True
    text: str
    raw_asr_text: str
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    hotword_corrected: bool = False
    audio_duration_ms: int = 0
    input_source: Literal["text", "manual", "browser_asr", "audio_asr"] = "text"
    asr_latency_ms: int | None = None
    user_edited: bool = False
    pointer_hint: list[float] | None = None
    intent_type: IntentType = "visual_qa"

    @field_validator("pointer_hint")
    @classmethod
    def validate_pointer_hint(cls, v: list[float] | None) -> list[float] | None:
        if v is None:
            return None
        if len(v) != 2 or not (0.0 <= float(v[0]) <= 1.0 and 0.0 <= float(v[1]) <= 1.0):
            raise ValueError("pointer_hint must be [x, y] within [0.0, 1.0]")
        return [round(float(v[0]), 4), round(float(v[1]), 4)]


# ---------------------------------------------------------------------------
# 3. RegionRequest (matches docs/INTERFACES.md 1:1)
# ---------------------------------------------------------------------------
class RegionRequest(BaseModel):
    type: Literal["RegionRequest"] = "RegionRequest"
    session_id: str | None = None
    round_index: int = Field(default=1, ge=1)
    requester: ControlMode = "autonomous"
    bbox_norm: list[float] = Field(min_length=4, max_length=4)
    max_bytes: int = Field(default=2600, ge=256, le=51200)
    quality_hint: int | None = Field(default=75, ge=8, le=95)
    visual_mode: VisualMode = "color"
    format: ImageFormat = "webp"
    reason: str = ""
    copilot_confirmed: bool = Field(default=False, strict=True)
    progress_tts_short: str = ""

    @field_validator("bbox_norm")
    @classmethod
    def validate_bbox_norm(cls, v: list[float]) -> list[float]:
        x1, y1, x2, y2 = (float(c) for c in v)
        if not (0.0 <= x1 < x2 <= 1.0 and 0.0 <= y1 < y2 <= 1.0):
            raise ValueError("bbox_norm must satisfy 0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1")
        return [x1, y1, x2, y2]


# ---------------------------------------------------------------------------
# 4. RegionPacket (matches docs/INTERFACES.md 1:1)
# ---------------------------------------------------------------------------
class RegionCropObject(BaseModel):
    format: ImageFormat
    visual_mode: VisualMode
    data_base64: str
    encoded_bytes: int
    meta_bytes: int


class RegionPacket(BaseModel):
    type: Literal["RegionPacket"] = "RegionPacket"
    session_id: str
    round_index: int
    accepted: bool
    reject_reason: str | None = None
    cache_hit: bool = False
    bbox_norm: list[float]
    crop: RegionCropObject | None = None
    used_bytes: int
    remaining_bytes: int
    cache_round: int | None = None
    patch_id: str | None = None
    quality_hint: int | None = None
    suggested_topup_bytes: int = 0


# ---------------------------------------------------------------------------
# 5. FinalReveal (matches docs/INTERFACES.md 1:1)
# ---------------------------------------------------------------------------
class SpeechOutputObject(BaseModel):
    spoken_script: str
    audio_base64: str | None = None
    ttfa_ms: int | None = None


class SummaryMetricsObject(BaseModel):
    total_used_bytes: int
    remaining_bytes: int
    request_count: int
    total_latency_ms: int


class FinalReveal(BaseModel):
    type: Literal["FinalReveal"] = "FinalReveal"
    session_id: str
    status: RevealStatus = "answered"
    answer_text: str
    evidence_bbox_norm: list[float] | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    abstained: bool = False
    speech_output: SpeechOutputObject
    summary_metrics: SummaryMetricsObject
    ground_truth_image_base64: str


# ---------------------------------------------------------------------------
# API Request Payloads
# ---------------------------------------------------------------------------
class UploadSceneRequest(BaseModel):
    image_base64: str
    scene_name: str = "用户上传场景"
    scene_type: str = "custom_upload"
    default_question: str = "画面中最关键的读数或文字是什么？"


class CreateSessionRequest(BaseModel):
    scene_id: str = "electronics_lab_01"
    control_mode: ControlMode = "autonomous"
    voice_mode: VoiceMode = "full"
    budget_bytes: int = Field(default=10240, ge=1024, le=102400)
    experiment: bool = Field(default=False, strict=True)
    smart_sender_enabled: bool = False
    thumbnail_format: ImageFormat = "webp"
    thumbnail_target_bytes: int = Field(default=1216, ge=400, le=4096)


class BudgetTopupRequest(BaseModel):
    additional_bytes: int = Field(ge=256, le=51200)
    confirmed_by: Literal["voice", "click"]
    reason: str = "用户确认追加视觉探索预算"


class TranscribeRequest(BaseModel):
    input_source: Literal["text", "manual", "browser_asr"] = "text"
    audio_base64: str | None = None
    mime_type: str = "audio/webm"
    audio_duration_ms: int = 0
    text_fallback: str | None = None
    user_edited: bool = False
    pointer_hint: list[float] | None = None


class SpeakRequest(BaseModel):
    text: str
    voice_mode: VoiceMode = "full"
    normalize: bool = True


class RevealRequest(BaseModel):
    answer_text: str = ""
    spoken_script: str | None = None
    status: RevealStatus = "answered"
    evidence_bbox_norm: list[float] | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    abstained: bool = False
    abstention_reason: str | None = None


# ---------------------------------------------------------------------------
# Role #4 agent turn (gateway <-> SessionExplorer bridge)
# ---------------------------------------------------------------------------
class AgentExploreRequest(BaseModel):
    """Ask Role #4 to explore a session autonomously for one voice question."""

    transcript: VoiceTranscript | None = None
    text: str | None = None
    pointer_hint: list[float] | None = None
    manual_bbox: list[float] | None = None
    copilot_confirmed: bool = False
    max_rounds: int | None = Field(default=None, ge=1, le=20)
    reset_memory: bool = False


class AgentExploreResponse(BaseModel):
    type: Literal["AgentResult"] = "AgentResult"
    session_id: str
    status: str
    message: str = ""
    # Role #4 FinalReveal shape (ground_truth_image_base64 is null here; the
    # gateway populates GT/TTS when the client calls POST /reveal).
    final_reveal: dict[str, Any] | None = None
    answer_text: str | None = None
    abstained: bool | None = None
    confidence: float | None = None
    proposed_request: dict[str, Any] | None = None
    clarification_question: str | None = None
    clarification_candidates: list[dict[str, Any]] = Field(default_factory=list)
    additional_budget_bytes: int = 0
    rounds: int = 0
    progress_hints: list[str] = Field(default_factory=list)
    status_history: list[str] = Field(default_factory=list)
    latency_ms: int = 0
    reveal_request: dict[str, Any] | None = None
    voice_transcript: dict[str, Any] | None = None
