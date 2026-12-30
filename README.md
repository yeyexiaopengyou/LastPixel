# LastPixel —— 如果整个世界只能传输 10KB

> **What Deserves to Be Seen?**  
> **neXus AI 竞赛 · Track 04 语音与多模态（Voice & Multimodal）**

当通信条件极度受限（例如一张 8MB 的 4K 高清图总共只允许传输 **10KB = 10,240 Bytes** 视觉数据）时，传统整图压缩会让所有文字、仪表读数与关键特征模糊不清。

**LastPixel** 将有限通信资源的分配权交给 AI 与人机语音协同闭环：通过 **自然语音提问（ASR）→ 口语意图路由 → 多轮受限主动视觉探索（Where to Look / How Clearly / When to Stop）→ 主动语音澄清与随时打断（Barge-in）→ 结构化语音播报（TTS）与可核验视觉证据**，实现任务驱动的声-视多模态主动感知。

---

## 项目概述

- **解决什么问题**：在极端弱网或低带宽现场（如一张数 MB 的 4K 高清图总共只允许传输 **10KB = 10,240 Bytes**），传统整图压缩会把仪表读数、铭牌文字压得糊成一片，导致无法识别。LastPixel 解决的核心问题是：在预算极其受限时，如何让 AI 与人通过语音协同，决定“该看哪里、看多清楚、何时停止”。
- **怎么做的**：采用物理隔离的发送端（`sender/`）与接收端（`receiver/`）架构。发送端先下发约 1.2KB 的全局极低清缩略图；接收端结合自然语音提问与画布空间指代，通过多轮局部高清切片按需“补清”关键区域，网关精确到 **1 字节** 实时扣减 `10,240 B` 账本，最终完成语音读数播报并揭晓原图对照与视觉证据框。系统提供 **Autonomous（AI 自主）/ Copilot（人机协同）/ Manual（人工）** 三种可对照模式。
- **用了哪些技术**：后端采用 Python FastAPI + WebSocket 网关与 Pillow 定字节 ROI 裁剪编码，严格隔离原图路径；感知与决策层融合多模态视觉语言模型（支持本地 Ollama `Qwen3-VL` 及云端 OpenAI 兼容 VLM）与本地 `RapidOCR` 交叉校验，配合 3×3 网格定位与多轮视觉记忆缓存；语音层支持工控热词 ASR、口语数值规范化 TTS 及 Barge-in 随时打断；前端采用纯原生 HTML/JS Canvas 实现左右分屏渐进锐化画布与六态声波交互。
- **做到哪一步（当前进度与关键验证结论）**：五人模块已完成全栈整合与离线全闭环验收（`dev` 分支通过前端 37 项五大 JSON 契约校验及后端全套离线单测与回归验证）：
  - **10KB 硬红线实测**：网关按图像 + 元数据精确到 1 字节扣账，实验室联调案例中缩略图实扣 `1,222 B`、首次局部高清切片实扣 `1,818 B`，全程仅用 **`3,040 B`（剩余 `7,200 B`）** 即锁定读数；超出剩余预算或单次低于 `256 B` 的请求由网关硬拒绝且不扣费，正式会话禁止越界追加。
  - **0B 缓存复用与诚实拒答**：同一区域二次命中或追问已见目标属性时直接复用视觉记忆缓存（新增视觉流量 **`0 B`**）；当切片证据不足、置信度不达标或离线无真模型面对未知实拍图时，系统明确触发**诚实拒答**并说明原因，不编造读数。
  - **下一步**：接入真实云端 / 本地 VLM 完成任意实拍图联机验收，并补齐评测集真人语音样本跑出正式 RQ1–RQ6 实测对比曲线后合入 `main`。

---

## 核心特性

- **10KB 严格物理红线**：发送端（`sender/`）与接收端（`receiver/`）物理隔离，原始高清图严禁被接收端直读；主网关（`communication/`）精确到 **1 字节** 扣减 `10,240 Bytes` 账本，超预算硬拒绝。
- **全链路语音多模态交互**：支持麦克风采音、VAD 静音自动结束、工控专业术语热词转写、多目标歧义主动语音澄清、流式 TTS 口语规范化播报（如 `12.36V` → “十二点三六伏”）及 Barge-in 随时打断；支持无麦/嘈杂环境一键退化文本输入。
- **三种控制模式无缝切换**：
  - **Autonomous（AI 自主模式）**：语音提问后全自动多轮定位、高清局部请求与语音汇报。
  - **Copilot（人机协同模式）**：支持“语音 + 点击空间指代”、AI 推荐虚线框确认、随时语音/手动接管与归还控制权。
  - **Manual（人类手动模式）**：手动框选与编码质量调节，建立人类决策实验基准。
- **左右分屏实时对比 & 终局三图揭晓**：左侧展示传统 10KB 整图压缩基线，右侧动态渲染局部渐进锐化拼图画布（Foveated Canvas）；任务结束并排揭晓 `Ground Truth`、`Acquired View` 与 `Visual Evidence`。
- **严谨实验评测体系**：内置 Group A/B/C/D（RQ1–RQ5）及 Group D-Text vs D-Voice（RQ6）自动化评测脚本。

---

## 快速开始（如何跑起来）

前端为纯原生 HTML/JS 静态页面（**无需 `npm install` 或构建步骤**）；后端基于 Python FastAPI + WebSocket。

### 方式一：10 秒零配置纯前端体验（无需装依赖、无需 API Key）

适合评委快速浏览界面、交互状态机、左右分屏对比与离线演示包回放：

```powershell
# 在仓库根目录启动静态文件服务（默认端口 5500）
python -m http.server 5500
```

浏览器（推荐 **Microsoft Edge / Chrome**）访问：
- `http://127.0.0.1:5500/frontend/`

> **无后端 / 断网兜底路径**：前端自动进入「离线真图仿真」模式；点击顶栏 **「离线演示包」** 可直接加载三号位生成的真实 Base64 切片回放包 `datasets/sample-replays.json`；无麦克风时自动支持文本输入，无云端 TTS 时自动回退浏览器原生 `SpeechSynthesis` 播报。

### 方式二：完整全栈运行（后端 FastAPI 网关 + 前端一体，端口 `8000`）

#### 1. 安装依赖（Python 3.11+）

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

*(可选：如需本地离线 OCR 或扩展依赖，可按需安装 `pip install -r receiver/perception/requirements-ocr.txt` 或 `pip install -r requirements-extras.txt`。)*

#### 2. 配置环境变量 `.env`（可选；无 Key 可直接走下方离线模式）

```powershell
copy .env.example .env
```

`.env` 核心配置项说明（**严禁将含真实密钥的 `.env` 提交到 Git**）：
- **视觉模型（VLM）**：
  - 方案 A（本地免费免 Key）：配置本地 Ollama，`VLM_PROVIDER=ollama`、`VLM_BASE_URL=http://127.0.0.1:11434/v1`、`VLM_MODEL_NAME=qwen3-vl:4b-instruct`
  - 方案 B（云端 API）：配置 `VLM_PROVIDER=qwen-vl` / `openai` / `gemini` 并填入对应 `VLM_API_KEY`、`VLM_BASE_URL`、`VLM_MODEL_NAME`
- **OCR**：`OCR_PROVIDER=rapidocr`（本地离线）或复用 VLM / `none`
- **语音（ASR / TTS）**：
  - **免费公网方案（推荐，Render 开箱即用）**：Groq Whisper ASR（`ASR_BASE_URL=https://api.groq.com/openai/v1`、`ASR_PROVIDER=whisper-large-v3-turbo`、填 `ASR_API_KEY`）+ 微软 `edge-tts` 免 Key TTS（`TTS_PROVIDER=edge-tts`，默认音色 `zh-CN-XiaoxiaoNeural`，可由 `TTS_VOICE` 覆盖）。启用前必须删除冲突的 `ASR_ENDPOINT` / `TTS_ENDPOINT` 及百炼 Key，并确保未设置 `LASTPIXEL_OFFLINE=1`。
  - **阿里百炼方案**：`ASR_ENDPOINT` 与 `TTS_ENDPOINT` 同时填百炼 WebSocket 地址 + 真实 Key（与 HTTP 方案互斥）；未配置任何语音时自动降级为前端文本输入 / 浏览器原生转写与 `SpeechSynthesis` 播报。

#### 3. 启动服务

* **无 API Key 离线全栈模式（推荐评审一键验收）**：
  ```powershell
  # Windows PowerShell（macOS/Linux 用: LASTPIXEL_OFFLINE=1 uvicorn ...）
  $env:LASTPIXEL_OFFLINE='1'
  uvicorn communication.server:app --host 127.0.0.1 --port 8000
  ```
* **联机真模型模式**（已配置 `.env` 后）：
  ```powershell
  uvicorn communication.server:app --reload --host 127.0.0.1 --port 8000
  ```

#### 4. 访问地址

| 入口 | 地址 | 说明 |
| :--- | :--- | :--- |
| **Web 主工作台** | `http://127.0.0.1:8000/app/` | 完整 Live Demo / Explorer / Benchmark 界面；顶栏可点击「10KB 联调 · 模拟识别」跑通 `/ws/demo` 端到端闭环 |
| **Agent 联调模式** | `http://127.0.0.1:8000/app/?agent=1` | 在自主与 Copilot 模式下启用四号位 `AgentExplore` 多轮视觉探索 |
| **健康检查** | `http://127.0.0.1:8000/api/health` | 查看预算标准、场景数、队友模块挂载与模型配置状态（绝不暴露 Key） |
| **API 调试台** | `http://127.0.0.1:8000/docs` | FastAPI 自动生成的 REST 接口文档 |

> 更多本地整合细节、Copilot 逐次确认与离线验收边界详见 [`docs/FULL_PRODUCT.md`](docs/FULL_PRODUCT.md) 与 [`docs/INTERFACES.md`](docs/INTERFACES.md)。

### 一键验收与自动化测试

```powershell
# 1. 前端 37 项五大 JSON 契约校验（Node.js）
node tests/frontend-contracts.test.mjs

# 2. 全栈后端单元测试（无需 API Key）
$env:LASTPIXEL_OFFLINE='1'
pytest -q

# 3. 评测框架自测 & 离线语音管道演练
python benchmark/selftest.py
python -m receiver.speech.demo_offline_pipeline --json
```

---

## 目录结构与五人专属代码领地

为实现**目录物理隔离、契约先行、并行零阻塞**，全仓严格按五人职责划分专属代码领地：

```text
LastPixel/
├── README.md
├── .env.example                     # 环境变量模板（严禁提交真实 .env 密钥）
├── requirements.txt
├── docs/
│   ├── PROJECT.md                   # 项目立项与开发说明（语音与多模态版）
│   ├── ARCHITECTURE.md              # 五模块零交叉依赖拓扑与双阶段架构
│   ├── INTERFACES.md                # 【三号位维护】五大唯一 JSON 接口契约与公平性硬边界
│   └── TASKS.md                     # 五人 1:1 分工领地、里程碑排期与 AI 编程防冲突护栏
├── sender/                          # 【三号位专属】原图物理隔离仓、缩略图与定字节 ROI 裁剪编码
├── communication/                   # 【三号位专属】FastAPI + WebSocket 主网关、10,240B 账本与路由
├── receiver/
│   ├── speech/                      # 【二号位专属】ASR / 流式 TTS、工控热词表、数值口语规范化
│   ├── perception/                  # 【四号位专属】VLM / OCR 视觉定位、局部读数与置信度评估
│   ├── decision/                    # 【四号位专属】三类语音意图路由、多轮预算决策与诚实拒答
│   └── memory/                      # 【四号位专属】多轮空间指代视觉记忆缓存与口语播报文案生成
├── frontend/
│   ├── index.html                   # 【一号位专属】Web 主工作台（Live Demo / Explorer / Benchmark）
│   ├── app.js                       # 【一号位专属】三模式交互状态机与网关通信控制
│   ├── voice-controller.js          # 【一号位专属】MediaRecorder 采音、VAD、TTS 播放与 Barge-in
│   ├── replay-card.js               # 【一号位专属】单局探索轨迹与语音对话回放归档卡
│   ├── styles.css                   # 【五号位专属】全站统一视觉设计规范
│   ├── pixel-canvas.js              # 【五号位专属】左右分屏画布与局部雷达锐化拼图动效
│   ├── charts.js                    # 【五号位专属】声波纹动效与 5 张实验评测曲线图表
│   └── assets/                      # 【五号位专属】静态视觉素材
├── benchmark/                       # 【二号位专属】RQ1–RQ6 自动化评测与统计脚本
├── datasets/
│   ├── sample-replays.json          # 【三号位专属】离线演示兜底数据包
│   ├── images/                      # 【二号位专属】实验室 / 设备铭牌 / 控制面板高清测试图集
│   └── audio_samples/               # 【二号位专属】标准语音提问录音集
├── tests/                           # 单元与契约校验测试
└── configs/                         # 公共运行配置
```

---

## 分支规划

| 分支名称 | 用途与主要负责人 |
| :--- | :--- |
| `main` | 稳定可演示版本（受保护，仅合并通过验收的版本） |
| `dev` | 团队日常集成与联调主分支 |
| `feature/pos1-workbench` | **一号位**：Web 主工作台、三模式交互流与前端语音控制器 |
| `feature/pos2-speech-bench` | **二号位**：ASR/TTS 语音引擎、多模态数据集与 RQ1–RQ6 自动评测 |
| `feature/pos3-gateway-sender` | **三号位**：Sender 图像编码、10KB 预算通信网关与唯一契约 |
| `feature/pos4-agent-core` | **四号位**：VLM/OCR 感知、多轮预算决策、语音意图路由与记忆 |
| `feature/pos5-canvas-visual` | **五号位**：全站视觉规范、高清渐进拼图画布、声波纹与实验图表 |

---

## 全员通用 AI 编程防冲突护栏（开工前必贴）

每次使用 AI 编程工具（Antigravity / Codex / Claude Code）编写代码前，**必须先粘贴以下约束**：

> “请严格按照 `docs/INTERFACES.md` 定义的 JSON 结构读写数据，本次任务只允许修改我负责的 `[填写你的专属目录或文件]`，严禁改动其他队友目录；接收端代码严禁读取 `sender/` 下的原始高清图路径或像素；所有 VLM / ASR / TTS API Key 仅通过后端 `.env` 环境变量读取，绝不写进前端代码或提交至 Git 仓库。”
