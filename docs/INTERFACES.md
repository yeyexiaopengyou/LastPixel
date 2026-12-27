# LastPixel 五大唯一 JSON 接口契约与公平性硬边界

> **维护者**：三号位（高望舒）  
> **契约原则**：所有模块严格按本文档定义的 5 个核心 JSON 数据结构通信；修改任何字段前必须先更新本文档并通知相关模块负责人。

---

## 一、五大核心数据结构概览

| 核心数据结构 | 生产方 → 消费方 | 核心字段概要 | 计费 / 公平约束 |
| :--- | :--- | :--- | :--- |
| **`SessionInit`** | 三号位 → 一/四/五号位 | 会话 ID、`budget_bytes`（默认 `10240`）、全局低清缩略图（~1.2KB）、传统 10KB 整图基线（仅展示对照）、原图宽高比、场景类型、交互模式 | 缩略图字节立即计入 10KB 账本；**绝不包含原图路径** |
| **`VoiceTranscript`** | 二号位 → 三/四/一号位 | ASR 实时/终态转写文本、置信度、术语修正标记、音频时长、用户手工改写标志、可选画布点击提示坐标 `pointer_hint` | 本地用户与接收端语音流量独立记录，不占 10KB 图像预算 |
| **`RegionRequest`** | 四号位 / 一号位 → 三号位 | 归一化坐标 `[x1, y1, x2, y2]`、目标清晰度/字节上限、可选视觉表征模式 `visual_mode`、请求理由、当前轮次、Copilot 确认态 | 网关预估超预算时硬拒绝，触发追问或诚实拒答 |
| **`RegionPacket`** | 三号位 → 一/四/五号位 | 局部裁剪图像 Base64、实际编码字节数、元数据字节数、累计已用/剩余预算、缓存命中标记 | **精确到 1 字节扣费**；重复命中缓存按 `0` 字节复用 |
| **`FinalReveal`** | 四号位 + 三号位 → 一/五号位 | 最终结论、证据 `bbox`、置信度/拒答态、口语播报文案与 TTS 音频、`Ground Truth` 对照图（仅终局下发） | 真实原图仅在终局揭晓阶段展示给用户，全程不对推理可见 |

---

## 二、标准 JSON Schema 契约定义（V0.1 基准模板）

### 1. `SessionInit`
```json
{
  "type": "SessionInit",
  "session_id": "sess_20261226_001",
  "scene_type": "electronics_lab",
  "control_mode": "autonomous",
  "budget_bytes": 10240,
  "used_bytes": 1228,
  "remaining_bytes": 9012,
  "aspect_ratio": 1.7778,
  "thumbnail": {
    "format": "webp",
    "data_base64": "<base64_encoded_low_res_thumbnail>",
    "encoded_bytes": 1216,
    "meta_bytes": 12
  },
  "traditional_baseline_10kb": {
    "format": "jpeg",
    "data_base64": "<base64_encoded_10kb_full_image_for_left_panel_only>",
    "encoded_bytes": 10190
  }
}
```
> **注意**：`traditional_baseline_10kb` 仅供前端左侧对照画布渲染（或 Group A 评测），**严禁下发给四号位接收端决策/感知模块**。

### 2. `VoiceTranscript`
```json
{
  "type": "VoiceTranscript",
  "session_id": "sess_20261226_001",
  "is_final": true,
  "text": "右上角第三个仪表的电压是多少？",
  "input_source": "audio_asr",
  "raw_asr_text": "右上角第三个仪表的电压是多少",
  "confidence": 0.97,
  "hotword_corrected": true,
  "audio_duration_ms": 2840,
  "asr_latency_ms": 310,
  "user_edited": false,
  "pointer_hint": null
}
```
> 当用户在 Copilot 模式边说话边点击画布时，`pointer_hint` 可传入归一化坐标 `[x, y]`（范围 `0.0 ~ 1.0`）。

`input_source` 可为 `text`、`manual`、`browser_asr` 或 `audio_asr`。缺失的置信度与识别延迟用 `null` 表示，实测零值保留。网关仅统计实际音频识别调用。无句子编号或时间戳时，流式 ASR 将本次流中完全相同的中间帧序列与终句视作重放，无法区分的真实重复也会合并。

### 3. `RegionRequest`
```json
{
  "type": "RegionRequest",
  "session_id": "sess_20261226_001",
  "round_index": 1,
  "requester": "autonomous",
  "bbox_norm": [0.68, 0.08, 0.92, 0.34],
  "max_bytes": 2800,
  "quality_hint": 75,
  "visual_mode": "color",
  "reason": "定位右上角第三个仪表表盘区域",
  "copilot_confirmed": true,
  "progress_tts_short": "正在定位右上角仪表"
}
```

### 4. `RegionPacket`
```json
{
  "type": "RegionPacket",
  "session_id": "sess_20261226_001",
  "round_index": 1,
  "accepted": true,
  "reject_reason": null,
  "cache_hit": false,
  "patch_id": "1",
  "quality_hint": 75,
  "bbox_norm": [0.68, 0.08, 0.92, 0.34],
  "crop": {
    "format": "webp",
    "visual_mode": "color",
    "data_base64": "<base64_encoded_roi_crop>",
    "encoded_bytes": 2640,
    "meta_bytes": 16
  },
  "used_bytes": 3884,
  "remaining_bytes": 6356
}
```

`patch_id` 在会话内唯一，轮号只用于显示。缓存命中沿用原 ID，须匹配坐标、编码、视觉模式和质量。此时 `crop.data_base64` 为空字符串，`encoded_bytes` 和 `meta_bytes` 均为 0。渲染和感知从各自缓存读取原图块，归档保留线上原包。

### 5. `FinalReveal`

普通上传自主模式下，WebSocket 可先返回 `Clarification` 或 `TurnAnswer`，此时允许继续提问，尚未下发原图。确定回答的 TurnAnswer 保留 decision_status=final_reveal_ready，memory_hit 表示是否复用答案。重复同一问题或要求“再说一遍”可复用上一答案。发送 `{"type":"RequestReveal"}` 确认当前答案。证据不足可直接终局拒答。回答的证据必须完整落在已收切片的覆盖并集内，允许拼接，不能有空隙，未提供置信度时为 `null`。终局冻结后，取图和提问需要开启新会话。

```json
{
  "type": "FinalReveal",
  "session_id": "sess_20261226_001",
  "status": "answered",
  "answer_text": "右上角第三个仪表显示的电压为 12.36V，当前处于直流（DC）测量模式。",
  "evidence_bbox_norm": [0.72, 0.12, 0.88, 0.24],
  "confidence": 0.95,
  "abstained": false,
  "speech_output": {
    "spoken_script": "右上角第三个仪表显示的电压为十二点三六伏，直流模式，共用六点五千字节。",
    "audio_base64": "<base64_encoded_tts_audio_or_null>",
    "ttfa_ms": 420
  },
  "summary_metrics": {
    "total_used_bytes": 6656,
    "remaining_bytes": 3584,
    "request_count": 3,
    "total_latency_ms": 4120
  },
  "ground_truth_image_base64": "<only_populated_by_sender_gateway_at_final_reveal>"
}
```

---

## 三、公平性硬边界约定

1. **原图零泄漏**：接收端任何模块（`receiver/*`）绝对不允许 import `sender/*` 或读取原图磁盘路径。
2. **字节全计量**：`10KB = 10,240 Bytes`；初始缩略图、每轮局部图及请求/响应必要坐标元数据均计入视觉预算。
3. **评测解耦**：RQ1–RQ5 统一使用标准文本题跑 Group A/B/C/D，确保视觉算法横向可比；RQ6 专测 Group D-Text vs D-Voice；严禁在测试集图片上人工写死坐标调参。

---

## 四、REST API、WebSocket 协议与队友模块挂载约定

默认服务启动：`uvicorn communication.server:app --reload --port 8000`（自动将 `frontend/` 挂载至 `/app`）。

### 1. REST Endpoints
| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/api/health` | 健康检查（返回预算标准、场景数、队友模块加载状态；绝不暴露 API Key） |
| `GET` | `/api/scenes` | 列出内置演示场景与已上传场景元信息（绝不含磁盘路径） |
| `POST` | `/api/scenes/upload` | 上传自定义高清图片 JSON（`image_base64` 支持纯 Base64 或 `data:image/...;base64,`）至 `sender/` 隔离仓 |
| `POST` | `/api/sessions` | 创建会话并返回 `SessionInit`（立即扣除缩略图与可选 Phase-2 热区元数据字节） |
| `GET` | `/api/sessions/{session_id}` | 获取当前预算、语音独立统计与会话状态 |
| `POST` | `/api/sessions/{session_id}/region` | 提交 `RegionRequest`，返回 `RegionPacket`（支持 0B 缓存复用与超预算硬拒绝） |
| `POST` | `/api/sessions/{session_id}/budget/topup` | 用户语音/点击确认后追加视觉预算 |
| `POST` | `/api/sessions/{session_id}/voice/transcribe` | 语音转写或文本兜底，返回 `VoiceTranscript`（独立记入语音账本，不占 10KB） |
| `POST` | `/api/sessions/{session_id}/voice/speak` | 口语规范化与 TTS 合成（缺 Key 或超时返回 `audio_base64: null` 由前端浏览器兜底） |
| `POST` | `/api/sessions/{session_id}/reveal` | 结束探索并输出 `FinalReveal`（仅此时允许导出 `ground_truth_image_base64`） |
| `GET` | `/api/sessions/{session_id}/replay` | 导出单局完整回放 JSON（含逐字节审计账本） |
| `GET` | `/api/baseline/traditional` | 对指定 `scene_id` 与 `budget_bytes` 运行 Group A 传统整图二分压缩 |
| `GET` | `/api/replays/sample` | 读取 `datasets/sample-replays.json` 离线预置演示包 |

### 2. WebSocket 双向实时通道（`/ws/sessions/{session_id}`）
- 客户端可发送：`VoiceInput`、`RegionRequest`、`BudgetTopup`、`BargeIn`、`RequestReveal`、`ping`
- 服务端实时推送：`SessionState`、`VoiceTranscript`、`ProgressHint`（≤12 字）、`RegionPacket`、`BudgetUpdated`、`BargeInAck`、`FinalReveal`

### 3. 队友模块无缝挂载 Hook（`communication/gateway.py` 自动探测）
- **二号位（`receiver/speech/`）**：`transcribe_audio(audio_bytes, mime_type, hotwords)`、`synthesize_speech(text, voice_mode)`、`normalize_spoken_text(text)`
- **四号位（`receiver/decision/`）**：`route_voice_intent(text, session_state)`

