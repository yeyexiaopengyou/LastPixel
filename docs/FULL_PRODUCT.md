# LastPixel 本地整合与运行手册

2026-12-28 香港时间 15:23 起整合，基线为本地 8548fff。仅在 integration/full-product-20261228 合入 origin/dev，保留原有离线工作台和正式预算约束。

普通上传默认沿用已验收的离线、多轮记忆路径。访问 `/app/?agent=1` 可在自主和 Copilot 模式下使用 AgentExplore。Copilot 每次确认只授权一张切片。服务端先发实际切片，再发 AgentResult，揭晓前不会下发原图。启用 `LASTPIXEL_OFFLINE=1` 时不加载真实模型，证据不足时拒答。

实验追加仅在 `/app/?agent=1&experiment=1` 下启用，明确确认后继续同一问题，不计入正式评测。可单独用 `asr=1` 开启录音上传，浏览器将录音转为单声道 16 kHz PCM16 WAV，需另行配置识别服务。未开启时保留浏览器转写。离线运行 `python -m tools.check_agent_workbench` 可复验双屏追加与确认。

| origin 分支 | 头提交 | 内容与处理 |
|---|---|---|
| main | 59e7d02 | 发送端保险库、网关、回放，已包含 |
| dev | fd799ea | 网关、追加续跑、澄清、多字段读数和网格定位 |
| feature/pos4-gateway-bridge | 8276084 | 已由 dev 包含 |
| feature/pos1-workbench | 70b1877 | 工作台、引导和回放，已包含 |
| feature/pos2-speech-bench | 3602517 | 语音、数据和评测，已包含 |
| feature/pos3-gateway-sender | 0431097 | 初始骨架，正式实现已在 main |
| feature/pos4-agent-core | 2982cd2 | 感知、探索和澄清，已包含 |
| feature/pos5-canvas-visual | db68fd4 | 画布、图表、契约校验，已包含 |
| feature/pos5-dotbg-20261226 | bda9a06 | 取 10 张模拟表计与用例，保留 dev 现有点阵背景和新版画布 |
| integration/live-agents | dd58a5f | AegisNet 仿真引擎，独立提交历史，排除 |
| fix/live-llm-integration | 41e1d08 | AegisNet 模型接入，独立提交历史，排除 |

## 本机运行

在项目根目录使用 PowerShell。已有 .venv 可从第四行开始。新环境安装依赖需要联网，运行示例无需密钥。仅绑定本机。

```powershell
py -3.13 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt websocket-client==1.9.0 playwright imageio-ffmpeg
.venv/Scripts/python.exe -m pip check
$env:LASTPIXEL_OFFLINE='1'
.venv/Scripts/python.exe -B -m uvicorn communication.server:app --host 127.0.0.1 --port 8000
```

浏览器打开 http://127.0.0.1:8000/app/ 。Ctrl+C 停止。健康检查用 /api/health。保持默认离线设置，不启用麦克风或真实模型。

## 交互与技术边界

1. Live Demo 顶栏点击「10KB 联调 · 模拟识别」。工作台向同源 /ws/demo 发送 RunDemo，返回一次独立会话回放。该入口固定使用电子实验室场景，独立于普通提问和自选图片。
2. RawImageVault 保存原图。SessionManager 扣缩略图费用，接收端只取得预算内缩略图。文字模拟转写经意图路由写入 MemoryEngine，SessionExplorer 通过 SessionManagerRequester 请求局部图。网关编码并按图像和元数据实扣，缓存命中零增量。决策输入排除传统对照图和热点字段。定位与视觉模型使用固定模拟结果，禁止用于准确率评测。
3. 感知融合与决策完成后 FinalReveal 才携带原图，显示对照、证据及播报文案。2026-12-28 离线复测中，固定实验室模拟读数 12.36V，置信度 0.99 也为模拟值。网关实扣缩略图 1,182 + 40 B、1 次局部请求 1,746 + 72 B，共 3,040 B，剩余 7,200 B。编码器版本可能影响大小。浏览器发声依赖本地语音支持。
4. 内置案例走浏览器本地仿真。普通上传图片经 POST /api/scenes/upload 和 /api/sessions 建会，再经 /ws/sessions/{session_id} 探索。自动模式调用会话内决策、感知和记忆模块。揭晓前可复述上一答案，追问同一目标的属性时用上一轮切片重新判断，二者均不新增视觉扣费。若证据不足，先提示取图成本，再由用户点击目标重新提问。Copilot 需逐次确认，Manual 仅传选区。离线没有真实识别模型，任意图片均明确拒答。Explorer 提供 20 张素材和会话回放。Benchmark 默认等待导入，只接受 lastpixel.benchmark.offline_summary.v0.1。缺失指标显示未知。点击查看模拟示例才会显示示例图表。模拟图片、演示读数和夹具不作为正式实验数据。
5. 通用网关使用 POST /api/sessions 及 /ws/sessions/{session_id}，见 INTERFACES.md。流式 ASR/TTS、手改锁、打断和兜底另由离线 CLI 演练。真实云端和任意图片识别未验收。

## 复验与视频交接

```powershell
$env:LASTPIXEL_OFFLINE='1'
$py='.venv/Scripts/python.exe'
& $py -B -m pytest -q -p no:cacheprovider
& $py -B benchmark/selftest.py
& $py -B -m receiver.speech.demo_offline_pipeline --json
& $py -B -m tools.check_workbench
```

评测自测会刷新 benchmark/results 下的夹具报告。浏览器检查使用本机 Edge 与临时回环端口，退出自动关闭。前端为静态页面，无 npm 构建步骤。Node 24.22.1、npm/npx 11.19.1、Playwright、Pillow 和 imageio-ffmpeg 内置 FFmpeg 9.0.2 可用，系统未发现独立 ffmpeg 命令。

建议审查后录制双画面对比、局部取证和扣账、揭晓、回放四段，始终标注模拟识别。避免将本地耗时标成真实云端延迟。


## 整合复审补充

- 正式会话最多 10,240 B，不能追加。实验会话须在创建时明确传 experiment=true，追加时显式提供 confirmed_by（voice 或 click）。切片最少请求 256 B，编码失败不扣费。cache_round 指向当前会话首传轮次，命中不重传图像，接收端复用已验证的原始切片。
- 回答须有已接收的切片及有效证据范围。拒答须有理由。终态冻结后只读回放，不能改答案或继续取图。固定实验室联调用独立临时会话，只通过该次回放访问。回放时切换场景和原图，追问前请新建会话。
- LASTPIXEL_OFFLINE=1 跳过配置文件。联机配置中 *_BASE_URL 仅接受 HTTPS，百炼流式使用 ASR_ENDPOINT 和 TTS_ENDPOINT，不能混用。密钥仅通过私有环境配置，严禁入库。HTTP 转写只接收标准单声道 16 kHz PCM16 WAV 或显式文本。无音频 TTFA 为 null，浏览器启动事件单独记录。打断时前端立即停播，网关取消会话的在途合成，返回 BargeInAck，已中止的揭晓任务回 TurnStopped。
- 可选依赖清单见 requirements-extras.txt。真实 RapidOCR 或 Ollama 验收需要额外安装模型并显式启用。未运行前不得把模拟准确率、耗时、压缩比作为实测结果。
