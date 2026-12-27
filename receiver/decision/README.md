# Decision Engine

## 稳定公共导出

`receiver.decision` 的稳定公共导出仅包括：

- `DecisionEngine`：确定性决策编排入口；支持可选依赖注入 `memory`、`locator`、`history`、`budget_policy`、`request_builder`、`perception`。
- `DecisionOutcome`、`DecisionStatus`：内部编排结果和状态枚举。`perception_result` 是内部类型，不是公共 JSON。
- `DecisionIntent`、`DecisionPlan`、`ValidationError`：内部决策模型和校验异常。

以下对象是实现细节，不由包根导出，也不承诺稳定：`BudgetPolicy`、`RegionRequestBuilder`、`validate_region_request`、`CandidateLocator`、`RegionMemory`、`HistoryProvider`、`PerceptionAdapter`、`PerceptionProtocol`。

## 网关挂载 Hook

`receiver.decision` 根导出的 `route_voice_intent(text, session_state)` 对应 `docs/INTERFACES.md` 的队友模块挂载约定，供 `communication.gateway.ExternalModelGateway.classify_intent` 自动探测调用：

- 返回 `{"intent_type": "visual_qa" | "spatial_copilot" | "system_control" | "unknown"}`，与 `VoiceTranscript.intent_type` 公共枚举一致；
- 内部 `DecisionIntent.SPATIAL_REFERENCE`（`spatial_reference`）映射为公共值 `spatial_copilot`；
- 空文本或非字符串文本返回 `unknown`；
- 协同确认类短语（确认、我来、放大、左边/右边、旁边等）与系统控制类短语（预算、切换模式、重播、静音、重置等）会被识别；`把预算设为…` / `提高预算` 等映射为 `add_budget` 控制动作。
- 单元测试见 `test_intent_hook.py`。

## Memory 接口

`DecisionEngine(memory=MemoryEngine())` 可直接使用 `MemoryEngine.resolve_reference(...)` 与 `find_cached_region(...)`。Decision 将目标描述、属性和空间描述组合为查询文本；点击坐标通过 `pointer_hint` 单独传递。仅当记忆返回已解析对象及有效 `bbox_norm` 时复用其区域。未命中、会话未初始化或适配失败均回退到 Locator、空间规则或安全的全局首轮规划，不抛出 `AttributeError`。记忆只提供区域提示，零字节复用仍须以网关 `RegionPacket.cache_hit` 为准。

## Perception 边界和调用顺序

Perception 是显式可选依赖。未注入时，Decision 只产出 `RegionRequest`，由上层按以下顺序调用：

1. Decision 生成 `RegionRequest`；网关返回 `RegionPacket`。
2. 上层将已接受 packet 和对应问题交给 `PerceptionEngine`；rejected packet 仅更新拒绝/预算状态，不进入 VLM/OCR。
3. 上层或注入 `PerceptionEngine` 的 Decision adapter 将 `PerceptionResult` 映射为公共 `FinalReveal`；内部 `PerceptionResult` 不得当作公共 JSON 发送。

注入 `perception` 后，Decision 负责安全校验视觉输入并构造 `PerceptionRequest`，只在拿到已接受 `RegionPacket` 时处理该 crop；`answered` 结果生成带证据框的公共 `FinalReveal`，`needs_refinement`、`ambiguity`、`insufficient_evidence` 按 Perception/Memory 的统一映射生成 `status="abstained"`、`abstained=true` 的诚实拒答 `FinalReveal`（与网关 `RevealStatus` 及前端拒答横幅一致；`docs/INTERFACES.md` 示例仍只展示 `answered`）。缩略图与 crop 的 Base64、图像格式和声明字节数会先校验。`traditional_baseline_10kb` 不读取、不转发。

## 契约约束

公共请求通过 `RegionRequestBuilder` 生成，字段与 `docs/INTERFACES.md` 示例完全一致，坐标为 `[x1, y1, x2, y2]` 且范围为 `[0,1]`。Contract 当前只给出 `visual_mode: "color"` 样例；其他枚举、拒绝态扩展及追加预算消息结构须由三号位确认，Decision 不自行扩展公共字段。
