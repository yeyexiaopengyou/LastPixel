# 二号位跨位接口与评测口径签字草案（Proposal / 待签字）

> **状态：Proposal，待团队签字后由三号位合入 `docs/INTERFACES.md`。** 本文件不替代 `docs/INTERFACES.md`，也不修改任何现行代码、测试、`datasets/`、`benchmark/` 文件。
>
> **起草：二号位（receiver/speech）｜ 日期：2026-12-27**
>
> **对齐基线（起草时只读核对，已落盘代码/文档为准）：**
> `receiver/speech/gateway_bridge.py`、`receiver/speech/turns.py`、`receiver/speech/adapters.py`、`receiver/speech/wording.py`、`receiver/speech/dashscope_adapter.py`、`benchmark/README.md`、`benchmark/eval_fields.py`、`datasets/images/README.md`、`datasets/audio_samples/README.md`。
>
> 每条格式：**默认推荐值 ｜ 二号位代码当前就绪状态 ｜ 需队友确认/可修改项**。文中无代码出处的新增项均明确标「待确认 / 代码未就绪」，不冒充现行契约。

---

## 0. 对齐核验总表（先看这张，争议时以代码为准）

| 事项 | 现行代码/文档事实 | 出处 |
|---|---|---|
| 协议大版本 | `version = 1`（事件里 key 名 `version`）；缺省可填 1，非整数或不等于 1 直接 `ValueError("version")` | `gateway_bridge.py:15,41-44` |
| 音频线格式（入+出） | `"pcm_s16le_16000_mono"`，常量 `PCM_FORMAT`；16kHz / 16bit / 单声道 PCM16，小端 | `gateway_bridge.py:16,50,83`、`adapters.py:75,92` |
| 轮次作用域 | `(session_id, turn_id)` 一对；每轮带 `seq`，v1 固定为 `1`（`Key(session_id, turn_id, seq)`） | `gateway_bridge.py:6-8,16,116`、`turns.py:12-16` |
| `chunk_seq` | 分片序号：每个方向独立、严格递增；入站从 0 起每片 +1，出站由桥接层计数 `next_output` 从 0 起 | `gateway_bridge.py:7,80-84,140-141` |
| `revision` | ASR 假设版本号：一轮内单调递增、只认更新的；与 `chunk_seq` 无关；DashScope 每句递增、最终帧为上一 revision+1 | `gateway_bridge.py:7`、`turns.py:129`、`dashscope_adapter.py:163,184-188` |
| 入站事件（共 4 种） | `audio_chunk` / `manual_edit` / `tts_request` / `cancel`，其余 `type` 直接报错 | `gateway_bridge.py:47-61` |
| 出站事件（共 7 种） | `asr_partial` / `asr_final` / `tts_audio_chunk` / `turn_completed` / `turn_error` / `browser_fallback_required` / `cancel_ack` | `gateway_bridge.py:72-94,133` |
| 桥接形态 | 进程内桥接（`GatewayBridge.handle(event)` 立即回 + `drain(session_id, turn_id)` 拉后续；传输分帧/编码不在本层，属外部） | `gateway_bridge.py:1-3,110,157` |
| 默认超时 | `timeout_ms = 5000`，ASR 与 TTS 各自独立按该时限执行 | `gateway_bridge.py:98`、`turns.py:67-71`、`adapters.py:30-35` |

---

## ① 对一号位（前端）

### F1 录音上传：入站只认 PCM16，不是文件格式

- **默认推荐值：** 前端录音以 `audio_chunk` 事件分片上行，每片字段固定为 `version=1`、`type="audio_chunk"`、`session_id`、`turn_id`、`chunk_seq`（本方向从 0 严格递增的整数）、`format="pcm_s16le_16000_mono"`、`audio_bytes`（非空、偶数字节的 PCM16）、`is_final`（bool，仅最后一片为 `true`）。浏览器 `MediaRecorder` 的 WebM/Opus **不直接上行**，必须先转码为上述 PCM（见 §② G3 责任归属待签）。
- **代码当前就绪状态：** ✅ 桥接层已强校验并拒绝其它格式（`format` 不符、空/奇数长度音频、非递增 `chunk_seq`、`is_final` 后再来分片均抛错，起轮前校验）。离线夹具路径 `decode_wav` 只接受完整 16kHz 单声道 PCM16 WAV（`adapters.py:83-104`），与线格式一致。
- **需确认/可改：** ①分片时长/字节数（线上任意偶数字节均可，建议固定小片，由一/三号位定）；②转码放前端还是网关（见 G3）；③`datasets/audio_samples/` 本地存档仍建议 16kHz/16bit/单声道 WAV，与线格式同源、无冲突。

### F2 播报接收：出站 `tts_audio_chunk` 同为 PCM16 流

- **默认推荐值：** 前端按 `tts_audio_chunk` 顺序播放：`chunk_seq`（出站方向从 0 递增）、`is_first_chunk`（=`chunk_seq==0`）、`audio_format="pcm_s16le_16000_mono"`、`audio_bytes`。前端用 WebAudio 等方式按 16kHz 单声道 PCM 解码连续播放，不等整段下完。
- **代码当前就绪状态：** ✅ 出站格式与入站同为 `PCM_FORMAT`（`gateway_bridge.py:83-84`）；TTS 适配层默认即 PCM（`dashscope_adapter.py:193`，mp3/wav 仅独立流/文件用，不进 `Turns`）；空/全静音首片被跳过不计首包（`turns.py:263-267`），前端收到的第一片即首个有效片。
- **需确认/可改：** 前端解码实现（一号位）；若一号位坚持收 mp3/wav，则需改桥接层出站格式——属契约变更，须三号位签字后改代码，本草案不默认改。

### F3 用户打断即停：`cancel` 是唯一停播通道，幂等静默

- **默认推荐值：** 用户打断/停播时前端（经网关）发 `{"type":"cancel","reason":<非空字符串>}`（轮次字段同 F1）。收到 `cancel_ack`（回带原样 `reason`）后前端立即停播、清掉未播队列；重复发 `cancel` 安全（幂等），但不保证每次都有回执——以停播动作为准，不以等回执才停。
- **代码当前就绪状态：** ✅ 取消在排空（`drain`）之前处理，未发送的音频/兜底不会在取消后漏出（`gateway_bridge.py:127-133`）；新开同 `session_id` 的下一轮也会停掉旧轮（`gateway_bridge.py:118-122`、`turns.py:82-85`）。⚠️ 细节：对不存在或已关闭的轮次发 `cancel`，桥接层返回空列表、**不回 `cancel_ack`**（`gateway_bridge.py:114-115,123-124`）。
- **需确认/可改：** 是否要求「每次 cancel 必回 ack」（现行不会）——默认推荐接受现行静默幂等；如三号位需要必回 ack，记为契约变更项。

### F4 手改转写锁定：一经手改确认，ASR 不得再覆盖

- **默认推荐值：** 用户改字后前端发 `{"type":"manual_edit","text":<非空字符串>}`。锁定后该轮以手改文本为准（`is_manual_edit=true`、`confidence=null`），后续迟到的 ASR 假设一律丢弃；`asr_final` 里保留原始 `raw_text`/`corrected_text` 供审计，但 `text` = 手改文本不可被覆盖。
- **代码当前就绪状态：** ✅ `Turns.confirm` 置 `state="confirmed"`、`manually_edited=True`、取消 ASR 任务并清队列（`turns.py:140-150`）；已手改的轮次不能再 `begin` 复用（`turns.py:79-81`）；播报中（`speaking`）发 `manual_edit` 被忽略（`gateway_bridge.py:134-136`）。
- **需确认/可改：** 手改入口何时可用——默认推荐「仅 ASR 阶段、播报开始前」与现行代码一致；播报中改字需求另开一轮，不在本轮锁定逻辑内。

### F5 兜底单轮防重：首包前失败才用浏览器播报，首包后断连禁重播

- **默认推荐值：** 收到 `browser_fallback_required`（带 `text`）时，前端用 `SpeechSynthesis` 朗读**该 `text` 原样一次**，同一轮只触发一次、触发后置位防重；对首包后才断连的轮次（`turn_error` 且 `failure_stage="after_first_chunk"`）**禁止**再用浏览器重播整句。`text` 是读法规范化后的文本（见 §③ P3），前端不要再自行改写数字/单位。
- **代码当前就绪状态：** ✅ 分界已在代码内：TTS 首个有效（非全静音）片到达前失败 → `browser_fallback`（桥接层转 `turn_error(operation="tts", failure_stage="before_first_chunk")` + `browser_fallback_required`）；已出首片后失败 → `interrupted`（转 `failure_stage="after_first_chunk"`，**不带**兜底事件）（`turns.py:272-280`、`gateway_bridge.py:88-94`）。⚠️ 代码只保证「只发一次兜底事件」；前端单轮防重（同一轮不重复朗读）须一号位实现。
- **需确认/可改：** `SpeechSynthesis` 的语速/音色由一号位定；如需兜底文本改走别的字段，属契约变更。

---

## ② 对三号位（网关 / 发送端 / 契约）

### G1 事件与字段契约（全量对齐现行桥接层，不新增字段）

- **默认推荐值：** 入站 4 种、出站 7 种即 §0 总表；所有事件统一带 `version`、`type`、`session_id`、`turn_id`、`seq`。入站必填校验：`audio_chunk` → `chunk_seq`/`format`/`audio_bytes`/`is_final`；`manual_edit` → `text`；`tts_request` → `raw_text`；`cancel` → `reason`（均为非空字符串，`gateway_bridge.py:47-61`）。
- **代码当前就绪状态：** ✅ 已实现。注意桥接层是**进程内**接口，线缆分帧/编码由网关侧负责（`gateway_bridge.py:2-3`）；`audio_bytes` 在线缆上如何编码（原始字节/Base64 等）本草案**不定义**，待三号位定（见确认项）。
- **需确认/可改：** ①线上 `audio_bytes` 编码方式；②是否接受 `version` 缺省填 1（现行接受）；③`seq` 未来是否放开 >1（现行恒 1，改动须改 `begin`/唯一性规则）。

### G2 `chunk_seq` vs `revision`、`session_id+turn_id` 作用域、取消幂等

- **默认推荐值：** 三个编号互不混用——`chunk_seq` 只管音频分片顺序（双向独立计数）、`revision` 只管 ASR 文本假设版本（单调递增、旧版丢弃）、`seq` 只管轮次版本（v1 恒 1）；一切状态以 `(session_id, turn_id)` 为键，错轮次事件不串扰；`cancel` 幂等（重复发不报错，见 F3）。
- **代码当前就绪状态：** ✅ 均已实现并有注释锁定（`gateway_bridge.py:5-8`）；`Turns.accept` 拒绝 `revision` 不大于现值的假设（`turns.py:129`）；同 `session_id` 开新轮自动停旧轮（`turns.py:82-85`）。
- **需确认/可改：** 轮次超时/回收策略（现行无轮次 TTL，只有 ASR/TTS 各 5000ms 执行超时）——网关侧会话回收规则待三号位补。

### G3 音频转码责任归属（二选一，须签字）

- **默认推荐值（推荐）：转码归网关/发送端。** 前端可直接上行任意浏览器格式，网关转成 `pcm_s16le_16000_mono` 分片再入桥接层；下行 PCM16 由前端直接解码播放。这样桥接层与 ASR 适配层（DashScope 固定 `format="pcm"`, `sample_rate=16000`，`dashscope_adapter.py:159`）零改动。
- **代码当前就绪状态：** ⚠️ 桥接层只认 PCM16，**不含**任何转码器；`datasets/audio_samples/README.md` 第 2 节同样把该事项挂在「待一/三号位确认」。
- **需确认/可改：** 若选前端转码（WebAudio 重采样到 16k PCM），桥接层同样零改动，但前端工作量与移动端一致性成本不同——请一号位表态后签字二选一；无人认领则为阻塞项。

### G4 原图与答案物理隔离红线（发送端侧）

- **默认推荐值：** 高清原图只在 `raw_images_sender_only/`（暂存待移交三号位发送端），推理期按需发送、接收端不读原图路径；题面只走 `prompts_inference_only/`（无答案字段）；答案/容差只走 `annotations_offline_only/`，接收端与推理日志严禁访问；`scene_group_id` 同源整组单集锁定，禁止跨 `dev`/`eval_test`。
- **代码当前就绪状态：** ✅ 数据侧已按三区隔离落盘（`datasets/images/README.md` §1：26 张原图、`questions.json` 72 题均为推理安全字段、不含答案/容差，清单已过防泄漏校验）。评测导出 `eval_inputs` 同样不导出任何评分字段（`benchmark/README.md` §5.4）。
- **需确认/可改：** 原图移交三号位的通道/时机与哈希核对方式由三号位定；红线本身不建议改。

### G5 10240B 预算硬上限与账本/缓存/重试扣费

- **默认推荐值：** 视觉预算硬上限 **10240B**：任何一轮的网关视觉实扣 `image_charged_bytes` 超过 **10240B**（或超过 plan 的 `budget_bytes`，取严）即违规，不论该轮是否答对/有终态；恰好 10240B 不算超。账本只认 `ledger.source="gateway_ledger"` 的 `image_charged_bytes`（视觉）与 `speech_charged_bytes`（语音，单列、不占 10240B）；禁止用文件大小/Base64 长度估算。重试按尝试（attempt）独立审计：被重试替代的尝试超预算也要检出并记异常（不改变分母）。
- **代码当前就绪状态：** ✅ 离线汇总器已按此口径实现：`absolute_visual_budget_cap_bytes=10240`（plan 填更大也按 10240 判超）、独立审计遍历全部尝试、非网关账本来源记 `LEDGER_SOURCE_NOT_GATEWAY`（`benchmark/README.md` §5.2.5）。
- **需确认/可改：** ⚠️ **缓存命中扣费规则代码里没有**（命中按实扣 0 还是按标价，待三号位给网关账本口径）；重试是否产生新账本行、归属哪一 attempt，请三号位在 `INTERFACES.md` 定死。语音字节是否另设上限也待定（现行只单列统计）。

### G6 三口径独立计时

- **默认推荐值：** 三个耗时各自独立、绝不混算，单位毫秒、缺失记 `null` 不填 0：
  1. `ttfa_tts_request_to_first_valid_chunk`：发起 TTS 请求 → 首片有效音频（桥接层内部以单调钟记录，`turns.py:250,263-267`）；
  2. `ttfa_answer_complete_to_first_audible`：答案生成完成 → 实际可听首段发声；
  3. `end_to_end_total`：任务发起 → 最终播报/终态。
  且只有「最终尝试 + 非 timeout 终态 + `tts.requested=true` + `tts.first_valid_chunk_received=true`」的记录才进耗时统计；无首包即使填 0ms 也剔除并记异常。
- **代码当前就绪状态：** ✅ 评测汇总器已实现该闸门与三口径分读（`benchmark/README.md` §5.2.3）；桥接层仅内部记录首片耗时（`first_audio_ms`，`turns.py:120-122`），**未**把三个计时点作为事件字段导出——导出字段名与时钟由三号位定。
- **需确认/可改：** 三个计时点的事件名/字段名与由谁打点（网关/前端/评测 runner）；推荐 runner 统一打点、网关提供单调钟时间戳。

---

## ③ 对四号位（感知决策）

### P1 终态触发规则：以 `asr_final` 为决策入口，三路文本全给

- **默认推荐值：** 四号位以 `asr_final` 作为感知决策触发（`partial` 只作展示不决策）；触发时同时拿到 `raw_text`（ASR 原文）、`corrected_text`（热词纠正后）、`text`（实际生效文本：未手改=`corrected_text`，已手改=手改文本）、`is_corrected`（`corrected_text != raw_text`）、`is_manual_edit`（是否手改）、`confidence`（手改后为 `null`）、`revision`、`audio_duration_ms`。手改确认同样走 `asr_final` 且 `is_manual_edit=true`，不另设触发事件。
- **代码当前就绪状态：** ✅ 出站字段齐备（`gateway_bridge.py:76-79`）；语义来源：`correct()` 只做受保护别名纠正（`wording.py:10-25`），`confirm()` 置手改并保留 raw/corrected（`turns.py:140-150`）。
- **需确认/可改：** 四号位若需要 `confidence` 在手改后保留原值——现行手改后恒 `null`，改动需动 `confirm`，请表态。

### P2 拒答归属与原始文案交接

- **默认推荐值：** 拒答/澄清由四号位产生**非空** `raw_text` 经 `tts_request` 交二号位播报；评分以四号位原始文案（及离线 `reference_answer`）为准，二号位只做读法规范化、不改原文与评分值（见 P3）。拒答是否为最终结果、是否允许多轮澄清，由四号位定义并在评测中记 `outcome="abstain"`（计入分母、不计正确，见 §④ E3）。
- **代码当前就绪状态：** ✅ 空文本播报会被拒绝（`turns.py:246-247` 抛 `empty answer`；桥接层要求 `tts_request.raw_text` 非空字符串，`gateway_bridge.py:57-58`）；澄清交互在评测口径里单列（`voice_only_clarification_events`，`benchmark/README.md` §5.1）。
- **需确认/可改：** 拒答固定文案模板与触发阈值归四号位；若拒答需带可播报文本之外的结构化字段（如原因码）——现行契约没有，属新增字段，须签字后加。

### P3 读法规范化不改原文与评分值

- **默认推荐值：** 四号位下发的 `raw_text` 是唯一事实文本；二号位送 TTS 前生成读法副本（数字/单位/型号按中文读法展开，如 `12.36V → 十二点三六伏`、`STM32F103 → S T M 三二 F 一零三`），浏览器兜底播的也是该副本；副本不回写、不参与评分、不参与术语 CER（CER 只取手改前 ASR 文本，见 §④ E3）。
- **代码当前就绪状态：** ✅ `spoken()` 只变换送入 TTS 的文本（`wording.py:78-79`，`turns.py:248,278`）；纠正层 `correct()` 对含左右/否定/单位受保护字符的别名默认不改，并做保护不变量复核（`wording.py:7,19-25`；夹具含左/右、有/没有、伏/毫伏误纠反例，`benchmark/README.md` §4）。
- **需确认/可改：** 型号逐字读法的分组风格（整体连读还是逐字）四号位可调热词/读法表；数值字面量本身禁止在规范化层改值（默认值不可改，改须签字）。

### P4 新轮次打断旧播报

- **默认推荐值：** 同 `session_id` 开新一轮即视为打断：旧轮播报/ASR 立即停、旧队列作废、不再向网关输出旧轮音频；旧轮已手改锁定（`manually_edited`）的轮次不可被新 `begin` 复用，须以新 `turn_id` 开轮。
- **代码当前就绪状态：** ✅ `Turns.begin` 停旧轮并清队列、取消其任务（`turns.py:82-85,88-97`），桥接层同步关旧流（`gateway_bridge.py:118-122`）；另可显式发 `cancel`（F3/G2）。
- **需确认/可改：** 四号位是否每次决策必开新 `turn_id`（推荐：是，一轮一决策）；多轮依赖题的上下文传递字段现行契约没有，待四号位提出并签字。

---

## ④ 全队共签评测口径（20 图 / 60 题）

### E1 数据口径：20 图 60 题 60 真人录音，`dev`/`eval_test` 零同源

- **默认推荐值：** 正式集 = `eval_test` 20 张开源实拍原图（`authorized_original`）/ 60 题 / 60 条真人录音（`human_recorded`）；调试集 = `dev` 6 图 / 12 题，另找素材、不占用正式配额。零同源跨集：`scene_group_id` 同组整组单集、图片 SHA-256 跨集查重、`image_id` 不跨集；题↔录音严格一对一双向回指。
- **代码当前就绪状态：** ✅ 数据侧已就绪至「图与题齐、录音待录」：正式 20 图 / 60 题 `pending_review`、真人录音 **0/60**（`pending_record`）；`dev` 6 图 / 12 题（`datasets/images/README.md` 开头、`datasets/audio_samples/README.md` 开头）。校验器拦截跨集同源组、SHA 跨集、录音共用/挂错题、合成进正式等（`benchmark/README.md` §3）。
- **需确认/可改：** 正式统计前须完成双人复核冻结（`pending_review → verified` + 记录版本与 sha256，`datasets/images/README.md` §1）；60 条真人录音何时录齐、由谁质检排期——请 Engineer/Joe 确认排期。

### E2 正式统计白名单：合成/文本降级/mock 一律不入

- **默认推荐值：** 正式统计只认同时满足：`split ∈ {eval_test, test}`、`non_formal=false`、`synthetic_fixture=false`、`is_synthetic=false`、`execution_mode="live"`、`record_kind="live_measurement"`、语音题 `input_audio_source="human_recorded"`（兼容别名 `audio_source`，双写须一致）。字段缺失按不满足处理、整行排除并计数留痕，绝不默认放行；`synthetic_fixture=true` 的输入正式模式整批拒绝（exit 2）。
- **代码当前就绪状态：** ✅ 汇总器正式模式白名单已实现（`benchmark/README.md` §5.1、§5.3 的 37 条反例）；字段映射集中在 `benchmark/eval_fields.py`（`eval_test→test`、`audio_source→input_audio_source` 统一小写、含 `synthetic` 即判合成，:18-62）。
- **需确认/可改：** `dev` 是否允许合成调试——现行暂定允许并告警（`W_SYNTHETIC_IN_DEV`）、绝不计正式；正式记录由谁在哪一步写入白名单布尔字段，待 runner 落地时定（本草案只锁口径）。

### E3 计分规则：数值单位容差与拒答计分

- **默认推荐值：**
  - 准确率三率分列：`accuracy_all_planned = correct/planned`、`accuracy_attempted = correct/attempted`、`accuracy_scored = correct/scored`；按计划题去重、只取 `final_attempt=true` 的最终尝试，重试不重复入分母。
  - 拒答（`abstain`）/超时（`timeout`）/缺失（`null`）均不计正确；拒答与超时进 attempted/scored 分母（以汇总器现行 `scored` 定义为准），缺失不进分子、单列缺失明细、不填 0。
  - 术语 CER：`(S+D+I)/参考术语总字符数`，仅 Unicode NFC 规范化，只取**人工改写前** ASR 文本（`text_stage="asr_before_manual_edit"`），`recognized=null` 的术语单列缺失不进分子分母。
  - 数值正确性按离线标注 `numeric_tolerance` + 单位换算规则判（答案侧字段只在 `annotations_offline_only/`，不进推理与 e2e 日志）。
- **代码当前就绪状态：** ✅ 三率、CER、免手操两定义（一律显式 false 才计，缺字段单列不推定）均已在汇总器实现（`benchmark/README.md` §5.2.1-5.2.4；夹具期望值见 §5.3，非正式成绩）。⚠️ 数值容差的具体数值/单位换算表在离线标注中待复核冻结，汇总器只消费 `outcome`。
- **需确认/可改：** ①数值容差策略（绝对/相对、单位允许的换算写法）由四号位/Tester 定稿；②拒答计分若改「拒答不进 scored」须先改汇总器口径并重跑夹具，不得单边改报表。

### E4 推荐最小消融实验对照表（提议，待全队签字）

同一 `run_batch`/`data_version`、同 60 题，只变一个因子：

| 条件ID（提议） | 变量 | 固定项 | 看什么 |
|---|---|---|---|
| `C0_text_baseline` | 文本输入（无语音） | 同题面/同图/同预算 | 感知决策上限（语音链路损耗对比基线） |
| `C1_voice_full` | 完整语音链路（真人录音→ASR→决策→TTS） | 同上 | 端到端准确率与三口径耗时 |
| `C2_voice_no_correct` | 关闭热词纠正（`correct` 恒等） | 其余同 C1 | 纠正层对 CER/准确率的净贡献 |
| `C3_voice_no_manual` | 禁止手改（免手操严格口径） | 其余同 C1 | 手改依赖度；与 C1 之差即人工兜底收益 |

- **代码当前就绪状态：** ⚠️ 汇总器已支持按 `condition_id` 分组输出（`benchmark/README.md` §5.2.1）；上表为**提议条件名**，尚无 runner、无实测数据，不引用任何夹具数字当成绩。
- **需确认/可改：** 条件集与命名由全队签字后冻结；新增条件须同步改 plan/records 的 `condition_id` 约定。

---

## 签字确认单（复制回复）

请各位置负责人按编号回复：**全同意**，或 **改第 X 条：<新值>**（X 形如 F2、G3、E3）。

- 一号位确认：F1、F2、F3、F4、F5（转码位置见 G3）
- 三号位确认：G1、G2、G3（二选一）、G4、G5（缓存/重试账本）、G6，并负责合入 `docs/INTERFACES.md`
- 四号位确认：P1、P2、P3、P4 及 E3 容差策略
- 全队确认：E1、E2、E3、E4，及 60 条真人录音的录制排期

> 未签字条目默认按「默认推荐值」推进开发，但不得据此宣称正式成绩；正式评测须待签字与数据冻结（E1）齐备后另行启动。
