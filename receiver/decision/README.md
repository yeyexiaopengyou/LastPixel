# Decision Engine

## 稳定公共导出

`receiver.decision` 的稳定公共导出仅包括：

- `DecisionEngine`：确定性决策编排入口；支持可选依赖注入 `memory`、`locator`、`history`、`budget_policy`、`request_builder`、`perception`。
- `DecisionOutcome`、`DecisionStatus`：内部编排结果和状态枚举。`perception_result` 是内部类型，不是公共 JSON。
- `DecisionIntent`、`DecisionPlan`、`ValidationError`：内部决策模型和校验异常。

以下对象是实现细节，不由包根导出，也不承诺稳定：`BudgetPolicy`、`RegionRequestBuilder`、`validate_region_request`、`CandidateLocator`、`RegionMemory`、`HistoryProvider`、`PerceptionAdapter`、`PerceptionProtocol`。

## Memory 接口

`DecisionEngine(memory=MemoryEngine())` 可直接使用 `MemoryEngine.resolve_reference(...)` 与 `find_cached_region(...)`。Decision 将目标描述、属性和空间描述组合为查询文本；点击坐标通过 `pointer_hint` 单独传递。仅当记忆返回已解析对象及有效 `bbox_norm` 时复用其区域。未命中、会话未初始化或适配失败均回退到 Locator、空间规则或安全的全局首轮规划，不抛出 `AttributeError`。记忆只提供区域提示，零字节复用仍须以网关 `RegionPacket.cache_hit` 为准。

## Perception 边界和调用顺序

Perception 是显式可选依赖。未注入时，Decision 只产出 `RegionRequest`，由上层按以下顺序调用：

1. Decision 生成 `RegionRequest`；网关返回 `RegionPacket`。
2. 上层将已接受 packet 和对应问题交给 `PerceptionEngine`；rejected packet 仅更新拒绝/预算状态，不进入 VLM/OCR。
3. 上层或注入 `PerceptionEngine` 的 Decision adapter 将 `PerceptionResult` 映射为公共 `FinalReveal`；内部 `PerceptionResult` 不得当作公共 JSON 发送。

注入 `perception` 后，Decision 负责安全校验视觉输入并构造 `PerceptionRequest`，只在拿到已接受 `RegionPacket` 时处理该 crop；对 `needs_refinement`、歧义、证据不足等非回答结果保留为内部状态；当前契约未授权其公共 FinalReveal status。仅 answered 结果生成公共 FinalReveal。缩略图与 crop 的 Base64、图像格式和声明字节数会先校验。`traditional_baseline_10kb` 不读取、不转发。

## 契约约束

公共请求通过 `RegionRequestBuilder` 生成，字段与 `docs/INTERFACES.md` 示例完全一致，坐标为 `[x1, y1, x2, y2]` 且范围为 `[0,1]`。Contract 当前只给出 `visual_mode: "color"` 样例；其他枚举、拒绝态扩展及追加预算消息结构须由三号位确认，Decision 不自行扩展公共字段。
