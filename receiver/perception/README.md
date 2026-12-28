# Perception Engine（四号位专属领地）

- **职责**：封装多模态视觉语言模型（VLM）与 OCR 交叉校验；基于低清缩略图与渐进复合画布（可叠加编号网格防框偏）定位目标、读取局部高清数字/文字，输出置信度与视觉证据坐标框。
- **红线约束**：严禁读取 `sender/` 原始高清图；推理输入只来自 `SessionInit.thumbnail`、`RegionPacket.crop` 与四号位记忆。
- **安全约束**：API Key 只从后端 `.env`/环境变量读取，绝不写进前端、公共 JSON、日志或 Git。

## 快速使用

```python
from receiver.perception import PerceptionEngine, PerceptionRequest, validate_region_packet

# 1) 从 .env 读取 VLM/OCR 配置并注入真实客户端（见下节）
engine = PerceptionEngine.from_env()

# 2) 缩略图或已接受的 RegionPacket.crop -> 校验后的 VisualInput
visual = validate_region_packet(region_packet)
result = engine.perceive(PerceptionRequest(
    question="读出屏幕上的电压",
    visual=visual,
    target_hint="数字万用表",
    requested_attribute="电压",
))

# 3) 映射为公共 FinalReveal（answered 或 abstained），再由网关下发
reveal = PerceptionEngine.to_final_reveal(
    result, memory_engine=memory, session_id=session_id,
    used_bytes=used_bytes, remaining_bytes=remaining_bytes,
)
```

也可以手动注入任意实现 `VLMClient.analyze(...)` / `OCRClient.recognize(...)` 的对象，并返回 `Observation`：

```python
engine = PerceptionEngine(vlm_client=my_vlm, ocr_client=my_ocr)
```

`PerceptionEngine.perceive(PerceptionRequest) -> PerceptionResult` 是唯一推理入口。`retry/fallback` 子模块不需要调用方直接使用。感知模块本身不创建网络连接；只有 `bootstrap.py`/`openai` 兼容客户端在执行时才发起请求。

## 首轮缩略图定位（ThumbnailVLMLocator）

`receiver/perception/locator.py` 实现 Decision 的 `CandidateLocator`：在**已付费的缩略图**上直接调用同一个 VLM/OCR 管线定位目标，返回整图归一化 bbox。这样首轮 `RegionRequest` 只请求目标 ROI，而不是先整图重传：

```python
from receiver.perception import ThumbnailVLMLocator

locator = ThumbnailVLMLocator(perception_engine, min_confidence=0.25)
bbox = locator.locate(session_id, "电压表", "电压", "右上角", session["thumbnail"])
```

定位失败（缩略图非法、模型无框、置信度低于阈值）返回 `None`，Decision 继续回退到点击/空间规则/整图首轮。`SessionExplorer.from_env()` 已自动装配它。

**编号网格防框偏**：`locator.py` 默认会在**仅用于定位的内存副本**上叠加 3×3 编号网格（`grid.py: overlay_numbered_grid`），提示 VLM 网格只作定位参考；叠加图与原图尺寸一致，所以返回的 `bbox_norm` 仍对应原图 0-1 坐标。读者（读数）调用始终使用原始 crop，不受网格影响；可通过 `ThumbnailVLMLocator(..., use_grid=False)` 关闭。

## 接入真实 VLM（本地 Qwen3-VL / 远程 Qwen-VL、GPT-4o、Gemini）

> **重要：`qwen3:8b` 是纯文本模型，不能看图。** 本机 Ollama 中 `qwen3:8b` 的 `capabilities` 只有 `completion/tools/thinking`，没有 `vision`。如果把它配成 VLM，模型会无视图片并凭语言先验编造读数。`check_ollama_vision()` 会在构建客户端时直接报错阻止这种静默降级。
> 本地请使用 **Qwen3-VL**：`qwen3-vl:8b-instruct`（更准）或 `qwen3-vl:4b-instruct`（8GB 显存更稳、更快）。

### 方案 A：本地 Ollama + Qwen3-VL（无需 API Key）

> 本机（四号位开发机）现状：已用本地 GGUF（`D:\黑客松\.tmp\qwen3-vl-4b`，Q4_K_M + mmproj）执行 `ollama create qwen3-vl:4b-instruct`，Ollama `127.0.0.1:11434` 已可直接服务（`capabilities` 含 `vision`），`LastPixel/.env` 已指向它，无需重复下载/导入。以下步骤供其他机器复现。

已经部署 Ollama 的机器上，把视觉模型导入为 `qwen3-vl:4b-instruct`（示例，约 3GB）：

```powershell
$dir = "D:\models\qwen3-vl-4b"; New-Item -ItemType Directory -Force -Path $dir | Out-Null
$base = "https://modelscope.cn/models/Qwen/Qwen3-VL-4B-Instruct-GGUF/resolve/master"
curl.exe -L --fail -o "$dir\Qwen3VL-4B-Instruct-Q4_K_M.gguf" "$base/Qwen3VL-4B-Instruct-Q4_K_M.gguf"
curl.exe -L --fail -o "$dir\mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf" "$base/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf"

# 主模型与 mmproj 必须在同一目录，FROM 指向目录（Ollama 自动配对视觉投影）
Set-Content "$dir\Modelfile" "FROM ." -Encoding ascii
Push-Location $dir; ollama create qwen3-vl:4b-instruct -f Modelfile; Pop-Location

ollama list   # 应出现 qwen3-vl:4b-instruct
```

若 Ollama registry 网络可达，也可直接 `ollama pull qwen3-vl:8b-instruct`。

然后在 LastPixel 根目录的 `.env` 中配置（`.env` 已被 `.gitignore` 忽略）：

```dotenv
VLM_PROVIDER=ollama
VLM_BASE_URL=http://127.0.0.1:11434/v1
VLM_MODEL_NAME=qwen3-vl:4b-instruct
VLM_API_KEY=
VLM_TIMEOUT_SECONDS=120
VLM_MAX_TOKENS=600
```

`VLM_BASE_URL` 不带 `/v1` 时工厂会自动补全；`VLM_API_KEY` 对 Ollama 可以为空（本地服务无需鉴权）。

### 方案 B：远程 OpenAI 兼容视觉模型

```dotenv
# 阿里云 DashScope（Qwen-VL）
VLM_PROVIDER=qwen-vl
VLM_API_KEY=sk-...
VLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
VLM_MODEL_NAME=qwen-vl-max

# OpenAI（GPT-4o 等）
# VLM_PROVIDER=openai
# VLM_BASE_URL=https://api.openai.com/v1
# VLM_MODEL_NAME=gpt-4o

# Gemini（OpenAI 兼容层）
# VLM_PROVIDER=gemini
# VLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
# VLM_MODEL_NAME=gemini-2.5-flash
```

支持：`VLM_PROVIDER=ollama | qwen-vl | openai | openai-compatible | gemini | none`。`none` 或缺少真实 Key 时不发远程请求，引擎走确定性 fallback。`VLM_TIMEOUT_SECONDS`（默认 60）、`VLM_MAX_TOKENS`（默认 600）、`VLM_TEMPERATURE`（默认 0）、`VLM_JSON_MODE`（默认 false，部分服务需要 `response_format` 时设为 true）。

> **DeepSeek 说明**：DeepSeek 官方 OpenAI 兼容 API 的 `deepseek-chat` / `deepseek-reasoner` 是纯文本模型，**不接受图片输入**。把 Key 配到 `VLM_API_KEY` 后客户端会被真实创建，但模型看不到缩略图/切片，请求会失败并进入诚实拒答（不会编造读数）。如果使用支持图片的 DeepSeek-VL 或兼容网关，设置 `VLM_PROVIDER=openai`、`VLM_BASE_URL=<OpenAI 兼容端点>`、`VLM_MODEL_NAME=<该网关的视觉模型名>` 即可，无需改代码。

### 客户端实现

`vlm_client.py`：

- `VLMClient` 协议与 `NullVLMClient`（未配置即抛 `RuntimeError`，引擎捕获后降级）。
- `OpenAICompatibleVLMClient`：标准库 `urllib` 实现，无额外依赖；向 `{VLM_BASE_URL}/chat/completions` 发送 `messages` + `image_url`（Base64 data URL），要求模型返回严格 JSON，并解析 `target / answer / text / bbox_norm / confidence / evidence_text / alternatives`。兼容模型把 `<think>...</think>` 或 Markdown 代码块包在 JSON 外的情况；`confidence` 缺省按 `0.0` 处理，百分比（1–100）自动折算到 `[0,1]`。
- `check_ollama_vision(base_url, model)`：调用 Ollama `/api/show`，确认模型具备 `vision` 能力；`qwen3:8b` 会被明确拒绝并提示改用 Qwen3-VL。

## 接入真实 OCR

`ocr_client.py` 提供两种真实后端，均返回内部 `Observation`（bbox 为请求 crop 内归一化坐标）：

| `OCR_PROVIDER` | 后端 | 说明 |
| :--- | :--- | :--- |
| `rapidocr` | `RapidOCRClient` | 本地离线 ONNX OCR（PaddleOCR 模型），中文/数字/单位；需 `pip install rapidocr onnxruntime`（可选依赖，见 `requirements-ocr.txt`） |
| `ollama` / `openai-compatible` / `openai` / `qwen-vl` / `gemini` | `OpenAICompatibleOCRClient` | 用视觉模型执行 OCR 提示词；可复用 `VLM_*` 配置，也可用 `OCR_BASE_URL / OCR_MODEL_NAME / OCR_API_KEY / OCR_TIMEOUT_SECONDS / OCR_MAX_TOKENS` 单独指定 |
| `vlm` | 复用 VLM 配置 | `OCR_PROVIDER=vlm` 等价于用当前 VLM 端点做 OCR |
| `none` | `NullOCRClient` | 关闭 OCR（仅 VLM 单模型，融合置信度乘 0.75，默认不会得到 `answered`） |

```dotenv
OCR_PROVIDER=rapidocr
OCR_MIN_SCORE=0.30
```

RapidOCR 的选择策略：优先选与问题属性单位匹配的读数行（电压→V、电流→A、电阻→Ω、温度→℃…），状态类问题（直流/交流/模式）优先不含数字的行，型号类问题优先同时含字母与数字的行；`answer` 取简短读数，`text` 保留全部识别行，`bbox_norm` 取所选行；识别不到文字时返回空 `answer` 与 `confidence=0`（不伪造答案，引擎继续走 refinement/abstain）。

## 融合、状态与诚实拒答

内部 `PerceptionResult` 字段为 `status`、`target`、`bbox_norm`、`answer_candidate`、`confidence`、`evidence_text`、`needs_refinement`、`ambiguities` 与 `fallback_used`；VLM/OCR 原始结构也保留在 Python 对象中供审计。它不是 `FinalReveal`，不得直接作为公共 JSON 发送。`status` 使用内部值 `answered`、`needs_refinement`、`ambiguity`、`insufficient_evidence`。

融合置信度为：`clamp(0.45 × VLM置信度 + 0.40 × OCR置信度 + 0.15 × 空间一致性, 0, 1)`。空间一致性：两框 IoU ≥ 0.35 为 1；一个框包含另一个框（嵌套证据）为 0.75；仅一方有框为 0.5；两框不匹配为 0。只有单一模型结果（另一方失败或无客户端）时再乘 0.75。各模型分值先限制在 `[0,1]`。数值一致性按归一化字符串或“数字+兼容单位”比较（`12.36 V` 与 OCR 的 `12.36` 视为一致；`V` 与 `A` 不一致）；若 OCR 只选中了错误的行首候选但其 `alternatives` 中存在与 VLM 一致的读数，也按一致处理并保留带单位的 VLM 写法。**多字段答案**：当结论是电压/电流/功率读数且画面文字中出现 DC/AC 时，`answer_candidate` 会规范化为“读数，DC 模式”（例如 `12.36V，DC 模式`）；VLM 已给出的单位/模式优先保留，不会把模式判断混入数值冲突判定。

VLM 与 OCR 的规范化读数不一致时不选择任一答案，返回 `needs_refinement`，答案置空并记录双方候选。目标类型或证据框明显冲突时返回 `ambiguity`。模型 bbox 非法或不在请求 crop 的全局 bbox 内时拒绝该融合结果并要求 refinement。高置信度、存在答案和证据框、且无冲突时才标记 `answered`。

两个客户端都未注入，或二者均失败时，返回确定性 `insufficient_evidence`：无答案、无证据框、置信度 `0.0`、说明无法确认并标记 `fallback_used=true`。

## FinalReveal 显式映射（含诚实拒答态）

`PerceptionResult` 不提供公共 `to_dict()`；`_debug_dict()` 仅供内部调试且带 `_internal_type` 标记。公共输出统一走 `reveal.py`，只生成契约定义字段：

```text
result.status == "answered" 且有答案与证据框 -> status="answered", abstained=false, 带 evidence_bbox_norm
其他所有内部状态                              -> status="abstained", abstained=true, evidence_bbox_norm=null
```

| 内部状态 | 公共 `status` | `abstained` | `answer_text` | `evidence_bbox_norm` |
| :--- | :--- | :--- | :--- | :--- |
| `answered`（有答案+证据框） | `answered` | `false` | 读数/结论 | 整图归一化证据框 |
| `needs_refinement` | `abstained` | `true` | “当前视觉证据还不足以确认答案，需要更清晰的局部图像。” | `null` |
| `ambiguity` | `abstained` | `true` | “画面信息存在歧义，无法可靠确认答案，系统拒绝猜测。” | `null` |
| `insufficient_evidence` | `abstained` | `true` | “当前视觉证据不足，无法可靠确认答案，系统拒绝猜测。” | `null` |

- 该映射与三号位 `communication/schemas.py` 已实现的 `RevealStatus = answered | abstained | budget_exhausted`、以及一号位前端按 `abstained=true → status="abstained"` 渲染拒答横幅/播报一致。`docs/INTERFACES.md` 的示例目前仍只展示 `answered`，建议契约维护者同步。
- 题述“只在 `answered` 时返回 `FinalReveal`”的限制已放开：`PerceptionEngine.to_final_reveal()`、`MemoryEngine.make_final_reveal_from_perception()`、`PerceptionAdapter.to_final_reveal()` 现在都会为拒答态生成公共 `FinalReveal`。
- `speech_output.spoken_script`：回答态为“结论 → 状态 → 已用/剩余字节”；拒答态为“拒答说明 → 已用/剩余字节”，不出现内部诊断或英文状态。
- `evidence_text` 仅供内部使用，不进入 FinalReveal；`needs_refinement`、`ambiguities`、`fallback_used` 也不会进入公共 JSON。
- `ground_truth_image_base64` 固定由四号位输出 `null`，最终值由网关在终局覆盖，四号位不读取或制造 Ground Truth。
- 感知层不生成 `budget_exhausted`（该状态属于 Decision 的预算分支，由网关/前端协商）。

## 输入安全与坐标

输入校验只接受缩略图对象或 `accepted=true` 的 `RegionPacket`；验证格式、严格 Base64、解码大小、声明字节数和包 bbox。VLM/OCR 输出的 bbox 一律是 crop 相对坐标 `[x1, y1, x2, y2]`；融合结果 `PerceptionResult.bbox_norm` 是整张缩略图归一化坐标。所有 bbox 必须有限且满足 `0 <= x1 < x2 <= 1`、`0 <= y1 < y2 <= 1`；映射后的证据框还必须落在对应 frame bbox 内。

## 环境加载与工厂

`bootstrap.py` 是唯一读取环境的地方：

- 优先级：进程环境变量 > `PERCEPTION_ENV_FILE` 指定的文件 > 仓库根 `.env` > 当前目录 `.env`。
- `.env` 支持注释、`export KEY=...`、单双引号；不会把值写入日志或异常。
- `create_vlm_client(env)` / `create_ocr_client(env)` 返回真实客户端；`build_perception_engine(env)` 组装引擎；`PerceptionEngine.from_env()` 是快捷入口。
- `describe_perception_config(env)` 只返回 provider/model/base_url/`api_key_configured`，用于 `/api/health` 之类的诊断，绝不返回 Key 原文。
- `verify=True`（默认）会探测本地 Ollama 模型是否具备视觉能力；Ollama 未启动或模型不存在时抛 `PerceptionConfigError`，避免“看似配置成功、实际一直 fallback”。需要跳过探测时传 `verify=False`。
- 示例配置见 `receiver/perception/.env.perception.example` 与根目录 `.env.example`。

## 自检与测试

```powershell
# 单元测试（不需要模型或网络；真实模型用例默认 skip）
python -m unittest receiver.perception.test_perception receiver.perception.test_clients

# 真实本地 RapidOCR（需 pip install rapidocr onnxruntime numpy pillow）
$env:LASTPIXEL_LIVE_OCR = "1"
python -m unittest receiver.perception.test_clients.LiveRapidOCRTests

# 真实本地 Qwen3-VL 端到端（读 .env；需 Ollama 已启动且模型具备 vision）
$env:LASTPIXEL_LIVE_VLM = "1"
python -m unittest receiver.perception.test_clients.LiveOllamaTests

# 人工检查：合成一张“12.36V / DC”仪表图，跑 VLM+OCR 融合并打印审计结果
python -m receiver.perception.live_check
# 额外跑多轮 SessionExplorer（内存内假网关负责裁剪，真实 VLM/OCR 负责定位和读数）
python -m receiver.perception.live_check --explorer
```

`live_check.py` 只在内存中生成合成图，不读取任何磁盘原图，可直接用来确认“模型真的看懂了图”。
