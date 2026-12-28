"""Exact 1-byte Visual Budget Ledger & Separate Voice Traffic Telemetry Ledger."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

DEFAULT_BUDGET_BYTES = 10240


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def measure_metadata_bytes(meta: dict[str, Any]) -> int:
    """Exact UTF-8 compact JSON byte length for required wire metadata."""
    return len(json.dumps(meta, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


class OverBudgetError(Exception):
    def __init__(self, requested_bytes: int, remaining_bytes: int, item_label: str = "region") -> None:
        self.requested_bytes = requested_bytes
        self.remaining_bytes = remaining_bytes
        self.shortfall_bytes = max(0, requested_bytes - remaining_bytes)
        self.item_label = item_label
        super().__init__(
            f"Over-budget rejection ({item_label}): requested {requested_bytes}B, "
            f"remaining {remaining_bytes}B (shortfall {self.shortfall_bytes}B)"
        )


@dataclass(frozen=True)
class BudgetLedgerEntry:
    entry_type: str
    encoded_bytes: int
    meta_bytes: int
    billed_bytes: int
    remaining_after: int
    note: str
    timestamp: str


@dataclass(frozen=True)
class BudgetSnapshot:
    budget_bytes: int
    used_bytes: int
    remaining_bytes: int
    over_budget_rejections: int
    topup_total_bytes: int
    request_count: int
    cache_hit_count: int

    def to_dict(self) -> dict[str, int]:
        return {
            "budget_bytes": self.budget_bytes,
            "used_bytes": self.used_bytes,
            "remaining_bytes": self.remaining_bytes,
            "over_budget_rejections": self.over_budget_rejections,
            "topup_total_bytes": self.topup_total_bytes,
            "request_count": self.request_count,
            "cache_hit_count": self.cache_hit_count,
        }


class VisualBudgetLedger:
    """Strict 1-byte atomic budget ledger enforcing 10KB = 10,240B."""

    def __init__(self, budget_bytes: int = DEFAULT_BUDGET_BYTES, *, experiment: bool = False) -> None:
        self.experiment = experiment
        if not experiment and budget_bytes > DEFAULT_BUDGET_BYTES:
            raise ValueError("formal budget exceeds 10240")
        if budget_bytes <= 0:
            raise ValueError("budget_bytes must be positive")
        self._budget_bytes = int(budget_bytes)
        self._used_bytes = 0
        self._over_budget_rejections = 0
        self._topup_total_bytes = 0
        self._request_count = 0
        self._cache_hit_count = 0
        self._entries: list[BudgetLedgerEntry] = []

    @property
    def budget_bytes(self) -> int:
        return self._budget_bytes

    @property
    def used_bytes(self) -> int:
        return self._used_bytes

    @property
    def remaining_bytes(self) -> int:
        return self._budget_bytes - self._used_bytes

    @property
    def entries(self) -> list[BudgetLedgerEntry]:
        return list(self._entries)

    def snapshot(self) -> BudgetSnapshot:
        return BudgetSnapshot(
            budget_bytes=self._budget_bytes,
            used_bytes=self._used_bytes,
            remaining_bytes=self.remaining_bytes,
            over_budget_rejections=self._over_budget_rejections,
            topup_total_bytes=self._topup_total_bytes,
            request_count=self._request_count,
            cache_hit_count=self._cache_hit_count,
        )

    def can_afford(self, total_bytes: int) -> bool:
        return total_bytes >= 0 and (self._used_bytes + total_bytes) <= self._budget_bytes

    def charge(
        self,
        entry_type: str,
        encoded_bytes: int,
        meta_bytes: int,
        note: str = "",
        count_as_request: bool = False,
    ) -> int:
        if encoded_bytes < 0 or meta_bytes < 0:
            raise ValueError("Byte counts must be non-negative")
        billed = int(encoded_bytes) + int(meta_bytes)
        if not self.can_afford(billed):
            self._over_budget_rejections += 1
            self._entries.append(
                BudgetLedgerEntry(
                    entry_type="rejected",
                    encoded_bytes=encoded_bytes,
                    meta_bytes=meta_bytes,
                    billed_bytes=0,
                    remaining_after=self.remaining_bytes,
                    note=f"HARD_REJECT({entry_type}, need={billed}B, rem={self.remaining_bytes}B): {note}",
                    timestamp=utc_now_iso(),
                )
            )
            raise OverBudgetError(billed, self.remaining_bytes, entry_type)

        self._used_bytes += billed
        if count_as_request:
            self._request_count += 1
        self._entries.append(
            BudgetLedgerEntry(
                entry_type=entry_type,
                encoded_bytes=encoded_bytes,
                meta_bytes=meta_bytes,
                billed_bytes=billed,
                remaining_after=self.remaining_bytes,
                note=note,
                timestamp=utc_now_iso(),
            )
        )
        return billed

    def record_cache_hit(self, note: str = "") -> None:
        self._cache_hit_count += 1
        self._entries.append(
            BudgetLedgerEntry(
                entry_type="cache_hit",
                encoded_bytes=0,
                meta_bytes=0,
                billed_bytes=0,
                remaining_after=self.remaining_bytes,
                note=note,
                timestamp=utc_now_iso(),
            )
        )

    def topup(self, additional_bytes: int, confirmed_by: str, note: str = "") -> BudgetSnapshot:
        if not self.experiment or confirmed_by not in ("voice", "click"):
            raise ValueError("explicit experiment confirmation required")
        if additional_bytes <= 0:
            raise ValueError("additional_bytes must be positive")
        self._budget_bytes += int(additional_bytes)
        self._topup_total_bytes += int(additional_bytes)
        self._entries.append(
            BudgetLedgerEntry(
                entry_type="topup",
                encoded_bytes=0,
                meta_bytes=0,
                billed_bytes=0,
                remaining_after=self.remaining_bytes,
                note=f"TOPUP +{additional_bytes}B via {confirmed_by}: {note}",
                timestamp=utc_now_iso(),
            )
        )
        return self.snapshot()


@dataclass(frozen=True)
class VoiceTelemetrySnapshot:
    asr_audio_bytes: int
    tts_audio_bytes: int
    asr_calls: int
    tts_calls: int
    avg_asr_latency_ms: float | None
    avg_ttfa_ms: float | None

    def to_dict(self) -> dict[str, int | float | None]:
        return {
            "asr_audio_bytes": self.asr_audio_bytes,
            "tts_audio_bytes": self.tts_audio_bytes,
            "asr_calls": self.asr_calls,
            "tts_calls": self.tts_calls,
            "avg_asr_latency_ms": self.avg_asr_latency_ms,
            "avg_ttfa_ms": self.avg_ttfa_ms,
        }


@dataclass
class VoiceTrafficLedger:
    """Separate telemetry ledger for local User <-> Receiver ASR/TTS traffic (0 impact on 10KB visual budget)."""

    asr_audio_bytes: int = 0
    tts_audio_bytes: int = 0
    asr_latencies_ms: list[int] = field(default_factory=list)
    tts_count: int = 0
    ttfa_latencies_ms: list[int] = field(default_factory=list)

    def record_asr(self, audio_bytes: int, latency_ms: int) -> None:
        self.asr_audio_bytes += max(0, int(audio_bytes))
        self.asr_latencies_ms.append(max(0, int(latency_ms)))

    def record_tts(self, audio_bytes: int, ttfa_ms: int | None) -> None:
        self.tts_audio_bytes += max(0, int(audio_bytes))
        self.tts_count += 1
        if ttfa_ms is not None:
            self.ttfa_latencies_ms.append(max(0, int(ttfa_ms)))

    def snapshot(self) -> VoiceTelemetrySnapshot:
        avg_asr = round(sum(self.asr_latencies_ms) / len(self.asr_latencies_ms), 1) if self.asr_latencies_ms else None
        avg_ttfa = round(sum(self.ttfa_latencies_ms) / len(self.ttfa_latencies_ms), 1) if self.ttfa_latencies_ms else None
        return VoiceTelemetrySnapshot(
            asr_audio_bytes=self.asr_audio_bytes,
            tts_audio_bytes=self.tts_audio_bytes,
            asr_calls=len(self.asr_latencies_ms),
            tts_calls=self.tts_count,
            avg_asr_latency_ms=avg_asr,
            avg_ttfa_ms=avg_ttfa,
        )
