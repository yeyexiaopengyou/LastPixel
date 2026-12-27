# LastPixel 本地整合与运行手册

2026-12-28 香港时间 00:39 拉取后以 origin/dev 为基底。远端 10 个分支与拉取前的跟踪引用一致，未发现标签。仅在本地 integration/full-product-20261228 整合。

| origin 分支 | 头提交 | 内容与处理 |
|---|---|---|
| main | 59e7d02 | 发送端保险库、网关、回放，已包含 |
| dev | 2d6237a | 最新多轮决策整合，基底 |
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
3. 感知融合与决策完成后 FinalReveal 才携带原图，显示对照、证据及播报文案。一次实测读数 12.36V，1 次局部请求，3024 B 已用，7216 B 剩余。编码器版本可能影响大小。浏览器发声依赖本地语音支持。
4. 普通提问、自主探索、协同确认、手动框选走浏览器本地仿真。Explorer 提供 20 张素材和会话回放。Benchmark 图表用于展示。模拟图片、演示读数和夹具不作为正式实验数据。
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
