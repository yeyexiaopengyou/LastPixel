"""Budget-aware quality policy; the gateway remains the accounting authority."""

from __future__ import annotations

from .models import BudgetAssessment


class BudgetPolicy:
    """Choose bounded request sizes without changing the gateway ledger."""

    def __init__(
        self,
        minimum_request_bytes: int = 256,
        initial_target_bytes: int = 1800,
        refinement_target_bytes: int = 1200,
        metadata_reserve_bytes: int = 128,
    ):
        if min(minimum_request_bytes, initial_target_bytes, refinement_target_bytes) <= 0 or metadata_reserve_bytes < 0:
            raise ValueError("budget policy values must be positive")
        self.minimum_request_bytes = minimum_request_bytes
        self.initial_target_bytes = initial_target_bytes
        self.refinement_target_bytes = refinement_target_bytes
        self.metadata_reserve_bytes = metadata_reserve_bytes

    def assess(self, remaining_bytes: int, round_index: int, requested_bytes: int | None = None) -> BudgetAssessment:
        if isinstance(remaining_bytes, bool) or not isinstance(remaining_bytes, int) or remaining_bytes < 0:
            raise ValueError("remaining_bytes must be a non-negative integer")
        target = requested_bytes or (self.initial_target_bytes if round_index <= 1 else self.refinement_target_bytes)
        target = max(self.minimum_request_bytes, target)
        spendable = max(0, remaining_bytes - self.metadata_reserve_bytes)
        if spendable >= target:
            return BudgetAssessment("request", target, remaining_bytes, 0, "")
        if spendable >= self.minimum_request_bytes:
            return BudgetAssessment("request", spendable, remaining_bytes, 0, "按剩余预算预留元数据并降低请求清晰度")
        deficit = max(0, target + self.metadata_reserve_bytes - remaining_bytes)
        if remaining_bytes == 0:
            return BudgetAssessment("budget_exhausted", 0, 0, deficit, "当前视觉预算已耗尽，无法继续可靠确认。可申请追加预算，或澄清目标后结束。")
        return BudgetAssessment("clarify_or_add_budget", 0, remaining_bytes, deficit, "剩余视觉预算不足以可靠读取目标。请澄清目标，或追加预算后继续。")

    @staticmethod
    def quality_for(max_bytes: int, refinement: bool = False) -> int:
        if max_bytes >= 2400:
            return 82 if refinement else 78
        if max_bytes >= 1400:
            return 72
        if max_bytes >= 800:
            return 62
        return 50
