# Decision Engine

## 稳定公共导出

`receiver.decision` 的稳定公共导出仅包括：

- `DecisionEngine`：确定性决策编排入口；支持可选依赖注入 `memory`、`locator`、`history`、`budget_policy`、`request_builder`、`perception`。
- `DecisionOutcome`、`DecisionStatus`：内部编排结果和状态枚举。`perception_result` 是内部类型，不是公共 JSON。
- `DecisionIntent`、`DecisionPlan`、`ValidationError`：内部决策模型和校验异常。
- `SessionExplorer`、`ExplorationOutcome`：四号位多轮自动探索闭环（惰性导出，避免与 Memory 的循环导入）。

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

## 多轮自动探索闭环（SessionExplorer）

`SessionExplorer` 把 Decision、Perception、Memory 和网关区域请求串成一个可运行的循环：

```text
Decision.plan -> RegionRequest -> [注入的 request_region 回调] -> RegionPacket
  -> Perception.perceive -> Memory.remember_region / remember_perception
  -> answered / abstained FinalReveal，或下一轮细化 RegionRequest
```

```python
from receiver.decision import SessionExplorer, SessionManagerRequester
from communication.schemas import RegionRequest   # 三号位网关的公共模型

# 服务启动时创建一次并复用（MemoryEngine 的会话记忆保存在这个实例里）
explorer = SessionExplorer.from_env()          # 读 .env，构建真实 VLM/OCR + 记忆 + 缩略图定位器
requester = SessionManagerRequester(session_manager, session_id, RegionRequest)
outcome = await explorer.run_async(session_init, voice_transcript, requester)

if outcome.final_reveal is not None:
    ...  # 直接得到公共 FinalReveal（answered 或 abstained）
elif outcome.clarification_question:
    ...  # 多目标歧义：播报澄清问句
elif outcome.status.value == "budget_exhausted":
    ...  # additional_budget_bytes 可提示追加预算
```

要点：

- `SessionExplorer` 自己持有并调用 `PerceptionEngine`，因此构造 `DecisionEngine` 时**不要**再注入 `perception`（会抛 `ValueError`，避免重复调用模型）。
- 每轮已接受的 `RegionPacket` 会写回 `MemoryEngine.remember_region`；每轮感知结果会写回 `remember_perception`（仅 `answered` 且置信度达标、VLM/OCR 框一致的对象）。多轮追问“刚才那个/它旁边那个”与缓存复用因此可以自动积累。
- 被拒绝的 `RegionPacket` 不进入 VLM/OCR，只用网关账本推进轮次与预算。
- `needs_refinement` 且有预算时自动规划下一轮；`ambiguity`、`insufficient_evidence`、达到 `max_rounds` 或预算耗尽时，输出公共 `status="abstained"` 的 `FinalReveal`；预算耗尽时 `ExplorationOutcome.additional_budget_bytes` 给出建议追加字节数。
- 多目标歧义时返回 `DecisionStatus.CLARIFICATION_REQUIRED`，`outcome.clarification_question` 与 `outcome.clarification_candidates` 直接供前端/网关播报澄清；`clarification_question` 示例：“你指的是电压表A、电压表B中的哪一个？”。
- `on_progress(text)` 每次过程提示（≤12 字，来自 `progress_tts_short` 或“正在识别局部读数”）都会回调；`ExplorationOutcome.progress_hints` 也保留完整序列，供网关 WebSocket 推送 `ProgressHint`。
- 网关侧同步/异步调用：`run(...)` 接收同步 `request_region`；`run_async(...)` 接收返回 packet 或 awaitable 的 `request_region`。两者共用同一状态机。`SessionManagerRequester(session_manager, session_id, RegionRequest)` 可直接作为 `request_region` 使用，把公共 `RegionRequest` 发给三号位网关并返回 `RegionPacket` 字典。
- Barge-in：`should_stop` 回调在每轮请求前检查；返回真时立即停止并给出 `DecisionStatus.ABORTED`，不再请求下一轮或调用模型。
- 记忆会话：默认自动为新 `session_id` 建会话；同一 `session_id` 的后续追问会复用已有记忆，`reset_memory=True` 可强制重置。
- 已通过网关 `POST /api/sessions/{session_id}/agent/explore` 与 WebSocket `AgentExplore` 接入（`communication/agent_bridge.py`，见 `docs/INTERFACES.md` 第四节的联调扩展）。网关仍独占 RegionPacket/账本/Sender；四号位只处理缩略图与已计费 crop。

## 契约约束

公共请求通过 `RegionRequestBuilder` 生成，字段与 `docs/INTERFACES.md` 示例完全一致，坐标为 `[x1, y1, x2, y2]` 且范围为 `[0,1]`。Contract 当前只给出 `visual_mode: "color"` 样例；其他枚举、拒绝态扩展及追加预算消息结构须由三号位确认，Decision 不自行扩展公共字段。

## Copilot 候选确认与 Barge-in

- `DecisionEngine.plan(..., copilot_confirmed=False)` 在 Copilot 模式下返回 `COPILOT_CONFIRMATION_REQUIRED`，并把候选 `RegionRequest`（`copilot_confirmed=false`）放在 `region_request` 中；该候选只是给前端画推荐框，不会发送给网关。
- 确认时调用 `plan(..., copilot_confirmed=True, copilot_candidate=<候选>)` 或 `SessionExplorer.run(..., copilot_confirmed=True, copilot_candidate=<候选>)`：跳过定位器、复用候选 bbox/字节/质量，并只在这时才允许产生要提交网关的请求。
- `SessionExplorer.run/run_async(..., should_stop=callable)` 在每个候选检查点（请求前、感知后返回前）检查打断；返回 `DecisionStatus.ABORTED` 且不产生 `final_reveal`。网关 WebSocket 的 `BargeIn` 通过 `AgentBridge.cancel(session_id)` 置位线程安全事件。
