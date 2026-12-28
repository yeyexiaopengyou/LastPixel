# Memory & Script Generator（四号位专属领地）

`memory_engine.py` 提供纯 Python、本地进程内的 session 级记忆，不读取磁盘图片、不导入 `sender/`、不依赖前端 DOM。所有输入都必须来自公共接口或感知模块明确给出的对象识别结果；对象识别记录是模块内部 API，不是公共 JSON。公开序列化只生成 `docs/INTERFACES.md` 定义的 `FinalReveal` 字段，不暴露内部记忆对象。

## 模块调用顺序

1. Decision 校验 `SessionInit` 和 `VoiceTranscript`，用 `resolve_reference(session_id, text, pointer_hint=...)` 解析内部记忆候选；拿到 bbox 后可用 `find_region(...)` 取 Decision 兼容的 `{"bbox_norm": [...]}`。
2. Gateway 返回 `RegionPacket` 后，Perception 先用 `validate_region_packet` 校验并构造 `VisualInput`，再由 `PerceptionEngine.perceive` 产生 `PerceptionResult`。
3. Memory 用 `remember_region(packet, request)` 缓存已接受且合法的视觉切片；用 `remember_perception(session_id, result, round_index=..., frame_bbox_norm=...)` 只写入可信对象。Perception fusion 已将 Observation 的 crop-local bbox 映射至整图坐标，所以 result bbox 不应再次映射；`frame_bbox_norm` 用于确认它落在本轮输入画面范围内。Decision 下一轮可读取这些候选。
4. 最终由编排层组装 FinalReveal。Memory 的指代结果、对象记录和缓存建议都是内部候选，不能作为公共 JSON 字段发送。

## 记忆结构

- `SessionMemory` 按 `session_id` 隔离，记录对象列表、RegionPacket 缓存、终态转写历史及最近对象 ID。`start_session` 重置同 ID 会话；`clear_session` 清除会话。
- `RememberedObject` 记录 `object_id`、标签、归一化 `bbox_norm`、字符串属性、置信度和轮次。`remember_object` 接受 perception 输出的显式字段。
- `RegionMemory` 记录 bbox、`visual_mode`、请求清晰度、轮次和经过字段白名单复制的 `RegionPacket`。不保存其他输入字段。

## 缓存键与命中规则

缓存由 `(session_id, visual_mode, bbox_norm, quality_hint)` 语义键索引；坐标使用契约中的归一化 `[x1,y1,x2,y2]`，容差 `1e-6`。`find_cached_region` 只返回同视觉模式、缓存 bbox 完全覆盖目标 bbox 且缓存质量不低于请求质量的缓存 RegionPacket 候选；优先选择覆盖面积最小者，再选择质量较高者。`find_region` 是给 Decision 注入的兼容适配器，只返回经过 bbox 校验的 `{"bbox_norm": [x1,y1,x2,y2]}` 或 `None`，不返回包或私有对象。两个查询结果都只是缓存/区域建议，不代表网关命中；只有收到 `RegionPacket.cache_hit == true` 才能认定零字节视觉复用。

相同区域以双向覆盖（容差内）判断；更大但完全覆盖目标的区域可复用；仅部分重叠不命中。质量只能通过配对的 `RegionRequest.quality_hint` 提供；未配 request 时质量按 0 处理。现有公共契约没有编码质量字段。

## 空间指代规则

1. 非空 `pointer_hint=[x,y]` 优先：唯一包含该点的对象胜出；命中多个对象返回 `ambiguous_pointer`。
2. “它旁边”“旁边那个”先于裸“它”判定，以最近对象为锚点。候选 bbox 在横/纵方向间隔不超过画面宽高的 0.10，且另一方向有交叠时算相邻；只有一个相邻对象才消解，多个返回 `ambiguous_adjacent`。
3. “刚才那个”“它”“这个仪表”“这个”关联最近一次显式记忆对象（不在“旁边”短语内时）。
4. 未有可靠候选时返回 unresolved，不能猜测对象。
5. 歧义时 `resolve_reference` 额外返回 `candidates`（`object_id/label/bbox_norm`）与 `clarification_question`（如“你指的是电压表A、电压表B中的哪一个？”）；它们只供 Decision/编排层内部使用，不进入公共 JSON。
6. **澄清回复按标签消解**：后续 transcript 恰好等于某个候选 label 时返回 `rule="label_match"`；带 ASCII 区分后缀的 label（如“电压表A”）也允许在句子中匹配。泛化 label（“仪表/屏幕”）只做精确匹配，不会抢走 `pointer_hint` 优先解析；多个标签同时命中返回 `ambiguous_label`。Decision 会把原始 transcript 一并传给记忆，避免目标词解析截断“电压表A”的 A。
7. `has_session(session_id)` 供编排层判断是否需要为新会话初始化记忆；同一会话的追问复用已有对象/区域/转写历史。

`pointer_hint` 在契约中是 VoiceTranscript 的归一化二维坐标。模块调用方可从该字段传值；对象与点击的最终关联语义还需一号位确认画布坐标映射及点击与转写的配对时序。

## 播报与澄清

- 多目标模板：`你指的是{候选1、候选2…}中的哪一个？`，最多列出 4 个候选。
- 无候选：`你指的是哪个目标？`；单候选：`你指的是{目标}吗？`
- `progress_prompt` 去除空白后截取前 12 个字符。
- `final_script` 按“答案 → 当前状态 → 已用/剩余字节”拼接；诚实拒答时按“拒答说明 → 已用/剩余字节”拼接。
- `make_final_reveal` 输出公共 `FinalReveal` 结构，接受 `answered` 与 `abstained` 两种状态：`answered` 必须带证据框且 `abstained=false`；`abstained` 必须 `abstained=true`，证据框可为 `null`。`ground_truth_image_base64` 固定为 `null`，不从输入或磁盘读取真值图。

## 测试案例（无需原图）

可在 LastPixel 根目录用 Python 标准库 `unittest` 或交互式 Python 执行：

1. 初始化两个 session，各写入同一 bbox 对象，验证通过不同 `session_id` 查询不会交叉。
2. 写入 bbox `[0.2,0.2,0.5,0.5]`、color、质量 70 的 RegionPacket；查询同框与内部 bbox 且质量 60 命中，查询外扩 bbox、quality 80 或 grayscale 不命中。
3. 对缓存建议执行 `confirmed_zero_byte_reuse`：`cache_hit=false` 为假，`cache_hit=true` 为真。
4. 写入两个不相邻对象，点击命中一个 bbox 时解析该对象；点击落在重叠框时返回 `ambiguous_pointer`。
5. 最近对象右侧唯一相邻对象可解析“它旁边那个”；存在两个相邻对象时不猜测并生成候选澄清句。
6. 检查过程提示长度 ≤12 字，最终播报顺序为答案、状态、字节；`make_final_reveal` 的 key 集与接口契约一致。

## 契约假设与未解决依赖

- 三号位网关 `communication/schemas.py` 已实现 `RevealStatus = answered | abstained | budget_exhausted`，一号位前端按 `abstained=true` 且 `status="abstained"` 渲染诚实拒答横幅与播报。Memory/Perception 现按该已实现约定把 `needs_refinement`、`ambiguity`、`insufficient_evidence` 统一映射为 `status="abstained"`、`abstained=true`、无证据框；`docs/INTERFACES.md` 的示例仍只展示 `answered`，建议契约维护者同步文档。四号位不生成 `budget_exhausted`（由 Decision 在预算分支表达）。
- `ground_truth_image_base64` 由 Sender/Gateway 在终局填充。Memory 暂输出契约字段 `null`，绝不读取或制造 Ground Truth；最终组装层须用 Gateway 的值覆盖。
- `RegionRequest.quality_hint` 与同轮 `RegionPacket` 的关联由调用方通过 `remember_region(packet, request)` 显式传入。
- 一号位尚需确认 `pointer_hint` 与 `VoiceTranscript` 的时间配对和画布坐标映射；当前按同坐标系归一化点处理。
- 不向 `FinalReveal` 添加字段，因此内部复用候选及指代解析结果不会序列化成额外公共 JSON。
