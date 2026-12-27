# Perception Engine（四号位专属领地）

- **职责**：封装多模态视觉语言模型（VLM）与 OCR 交叉校验；基于低清缩略图与渐进复合画布（可叠加编号网格防框偏）定位目标、读取局部高清数字/文字，输出置信度与视觉证据坐标框。
- **红线约束**：严禁读取 `sender/` 原始高清图。

## 使用方式

```python
from receiver.perception import (
    Observation, PerceptionEngine, PerceptionRequest,
    validate_region_packet,
)

visual = validate_region_packet(region_packet)
engine = PerceptionEngine(vlm_client=vlm_adapter, ocr_client=ocr_adapter)
result = engine.perceive(PerceptionRequest(
    question="读出屏幕上的电压",
    visual=visual,
    target_hint="数字万用表",
    requested_attribute="电压",
))
```

`vlm_adapter` 和 `ocr_adapter` 由调用方注入，分别实现 `VLMClient.analyze(...)` 与 `OCRClient.recognize(...)`，返回 `Observation`。稳定唯一入口是 `PerceptionEngine.perceive(PerceptionRequest) -> PerceptionResult`；调用方只需导入公开导出类型，不需要调用 fusion/fallback 子模块。本模块不创建网络连接、不读取环境变量，也不包含任何密钥。只向 `validate_thumbnail` 提供 `SessionInit.thumbnail`，只向 `validate_region_packet` 提供 `RegionPacket`。

## 内部结构与冲突策略

内部 `PerceptionResult` 字段为 `status`、`target`、`bbox_norm`、`answer_candidate`、`confidence`、`evidence_text`、`needs_refinement`、`ambiguities` 与 `fallback_used`；VLM/OCR 原始结构也保留在 Python 对象中供审计。它不是 `FinalReveal`，不得直接作为公共 JSON 发送。`status` 使用内部值 `answered`、`needs_refinement`、`ambiguity`、`insufficient_evidence`。

融合置信度为：`clamp(0.45 × VLM置信度 + 0.40 × OCR置信度 + 0.15 × 空间一致性, 0, 1)`。空间一致性：两框 IoU ≥ 0.35 为 1；仅一方有框为 0.5；两框不匹配为 0。只有单一模型结果时再乘 0.75。各模型分值先限制在 `[0,1]`。

VLM 与 OCR 的规范化读数不一致时不选择任一答案，返回 `needs_refinement`，答案置空并记录双方候选。目标类型或证据框明显冲突时返回 `ambiguity`。模型 bbox 非法或不在请求 crop 的全局 bbox 内时拒绝该融合结果并要求 refinement。高置信度、存在答案和证据框、且无冲突时才标记 `answered`。

## 输入安全与坐标

输入校验只接受缩略图对象或 `accepted=true` 的 `RegionPacket`；验证格式、严格 Base64、解码大小、声明字节数和包 bbox。VLM/OCR 输出的 bbox 一律是 crop 相对坐标 `[x1, y1, x2, y2]`；融合结果 `PerceptionResult.bbox_norm` 是整张缩略图归一化坐标。所有 bbox 必须有限且满足 `0 <= x1 < x2 <= 1`、`0 <= y1 < y2 <= 1`；映射后的证据框还必须落在对应 frame bbox 内。

## FinalReveal 显式映射

`PerceptionResult` 不提供公共 `to_dict()`；`_debug_dict()` 仅供内部调试且带 `_internal_type` 标记。公共输出必须调用 `MemoryEngine.make_final_reveal_from_perception(...)`（或 `PerceptionEngine.to_final_reveal(...)` 委托该 mapper），只生成契约定义的 FinalReveal 字段。

- `answer_candidate → answer_text`，`bbox_norm → evidence_bbox_norm`，`confidence → confidence`。
- `answered → status=answered, abstained=false`。
- 只有 `answered` 且存在经过校验的证据框时才映射为公共 `FinalReveal`。
- `insufficient_evidence`、`needs_refinement` 和 `ambiguity` 保持内部结果；公共契约没有明确授权对应 status 值或拒答结构，需由三号位确认。
- 成功回答时输出已验证且映射到整图坐标的证据框。
- `evidence_text` 仅供内部使用，不进入 FinalReveal；`needs_refinement`、`ambiguities`、`fallback_used` 也不会进入公共 JSON。

## Fallback

两个客户端都未注入，或二者均失败时，返回确定性 `insufficient_evidence`：无答案、无证据框、置信度 `0.0`、说明无法确认并标记 `fallback_used=true`。单一客户端失败可使用另一方结果，但置信度乘以 `0.75`，同时在 `ambiguities` 记录失败来源；因此默认不会把单模型猜测当作双重确认。
