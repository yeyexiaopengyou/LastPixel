# LastPixel 语音模块

在项目根目录用 Python 3.11+ 运行，无需装包、配置密钥或联网。

```powershell
python -B -m unittest -v receiver.speech.test_speech
```

## 离线用法与验证范围

同一会话只保留一个活跃轮次。新轮会停止旧轮并清空旧队列。只有尚未手改确认、尚未完成、失败或取消的轮次才允许提高 seq。识别失败后如需改用文本回答，请开新轮。已结束的轮次仍可用 cancel 清空待发事件，原终态保持不变。

识别和朗读各自从调用开始计算一次总超时，包含流关闭时间，收到新块不会续期。超时后丢弃迟到结果并请求取消。厂商适配器需支持异步取消，避免同步阻塞事件循环。

- `turns.py` 中的 `Turns` 在同一个 asyncio 事件循环内管理并发。先用 `begin(Key(session_id, turn_id, seq))` 开轮。seq 暂作轮内版本号，递增替换旧版本。识别片段另按 revision 递增。每轮一个识别流和一个朗读流，分别用独立任务运行 `listen(key, wav, engine)` 和 `speak(key, answer, engine)`。用 `pop(key)` 按顺序取事件，空队列返回 None。
- `transcript(key)` 保留原文 raw、热词修正 corrected、修正标记 was_corrected 和当前文本 text。置信度缺失用 None。开始朗读前可用 `confirm(key, text)` 确认手改，清除待发字幕并拒绝迟到更新。识别失败只发 asr_error，可转文本输入。
- `wording.py` 仅修正白名单词，保护方位、否定、数值和单位。`spoken` 只生成朗读副本。型号逐字符读，五位及以上整数暂逐位读。
- `cancel(session_id, turn_id)` 首次返回 True 表示本地已清队列、阻断后续输出并请求停止任务，重复或未知轮次返回 False。已取消轮次不可复用。管理器按会话生命周期释放。已发到前端的数据仍需前端按版本丢弃、停播并清队列。
- 朗读成功发 audio 和 done。第一块非静音 PCM 入队前失败只发一次 browser_fallback，携带规范化文案。之后失败只发 interrupted，禁止从头重播。`first_audio_ms(key)` 用单调钟记录发起合成到首块有效音频的间隔，不代表浏览器开始发声。
- `test_speech.py` 只用合成字节和 Stub，覆盖读法、误纠、音频校验、超时、断连、手改、乱序、并发取消及首包前后故障。没有使用正式图片、题目或录音。

## 待联调

`adapters.py` 定义 StreamingASR 与 StreamingTTS 异步生成器协议。当前 listen 校验完整 WAV 后分成 20 ms 的 16 kHz 单声道 PCM16，末块可以更短。只检测全零静音和基本容器损坏。实时采音、厂商连接、浏览器实际朗读均未接入。

后端用 `CloudConfig.from_env()` 读取 ASR_API_KEY、ASR_ENDPOINT、ASR_MODEL、TTS_API_KEY、TTS_ENDPOINT、TTS_VOICE 和 SPEECH_TIMEOUT_MS（默认 5000 毫秒）。把 timeout_ms 传给 Turns，具体厂商适配器由调用方注入。禁止记录密钥或完整配置。

等三号位确认网关音频封装与转码、分块和序号、字幕终态与手改、取消确认、错误及降级事件、计时点。再与一号位验证停播和浏览器兜底，与四号位确认多段文案顺序。选定厂商并获调用授权后用调试录音验证真实识别、首包耗时和读法。
