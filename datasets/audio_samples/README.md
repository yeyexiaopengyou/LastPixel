# LastPixel 语音测试样本说明（`datasets/audio_samples/`）

> **当前真实覆盖量（实时如实披露）**：
> - 正式测试集真人录音（`eval_test/human_recorded/`）：**48 / 60 条**（第 1 部分 `001` ～ `012` 与第 3/4/5 部分 `025` ～ `060` 已转码入库：**31 条 `verified` + 17 条 `pending_review`**，仅剩第 2 部分 12 条 `pending_record`）
> - 调试集真人录音（`dev/human_recorded/`）：**5 / 12 条 `verified`**（首批 5 条 `★优先试录` 真人 WAV：`AUD-DEV-001/003/005/009/012.wav` 已完成 `16kHz/16-bit/mono PCM` 转码、自动质检与人工逐条试听复核入库；其余 7 条 `pending_record`）
> - 调试集合成语音（`dev/tts_synthetic_non_eval/`）：**0 条**（仅限联调，**严禁进入正式统计**）
> - 正式录音清单已更新：[audio_manifest.json](audio_manifest.json) / [audio_manifest.csv](audio_manifest.csv)（共 53 条真实录音并已通过 `benchmark/validate_data.py` 双向一对一及磁盘 SHA-256 校验，不含任何伪造录音或 API 密钥）。

---

## 1. 目录结构与隔离原则

```text
datasets/audio_samples/
├── README.md                              # 本说明文档与一键质检入库指南
├── audio_intake.py                        # 零依赖真人录音质检与一键生成清单脚本（仅标准库）
├── test_audio_intake.py                   # 纯离线自测脚本（仅在系统临时目录运行，零假音频残留）
├── audio_manifest.json / .csv             # 真实录音清单（当前含 dev 5 条 + eval_test 48 条 = 53 条真人录音）
├── audio_manifest.template.json           # 录音清单与质检空白模板（JSON，真实覆盖量 = 0）
├── audio_manifest.template.csv            # 录音清单与质检空白模板（CSV 表头，0 条数据）
├── recording_checklist.md                 # 供 Joe 直接照读的录音清单与自检表（dev 12 + eval_test 60）
├── speech_vendor_notes.md                 # 云端流式 ASR/TTS 候选对比（仅基于文档，本机未实测）
├── eval_test/                             # 【正式测试集】目标 60 条真人录音，与 20 图 60 题一一对应
│   └── human_recorded/                    # 仅允许存放已核验的真人录音（严禁放入合成语音或调试录音）
└── dev/                                   # 【调试集】另找素材，不计入正式 60 条
    ├── human_recorded/                    # 调试用真人录音（优先录 5 条 ★优先试录 跑通最小链路）
    └── tts_synthetic_non_eval/            # 合成语音样例（仅限开发联调，严禁混入正式统计）
```

### 硬性规则

1. **来源严格隔离（`source`）**：
   - `human_recorded`：真人录制语音，只有它能进入正式实验（RQ6 / 语音端到端评测）。
   - `tts_synthetic`：TTS 合成语音，**只能放在 `dev/tts_synthetic_non_eval/`**，仅用于离线联调或异常测试，**严禁进入正式统计**。
2. **状态严格流转（`review_status`）**：
   - `pending_record`：已定题面，尚未录制。
   - `pending_review`：已录完文件，尚未完成解码、静音、截断与文本一致性核查。
   - `verified`：已通过全部质检，可正式入库使用。
3. **无语义文件名（防泄答案）**：
   - 正式集：`AUD-EVAL-001.<ext>` ～ `AUD-EVAL-060.<ext>`
   - 调试集真人：`AUD-DEV-001.<ext>` ～ `AUD-DEV-NNN.<ext>`
   - 调试集合成：`AUD-DEV-SYN-001.<ext>` ～ `AUD-DEV-SYN-NNN.<ext>`
   - **严禁**在文件名里写参考答案、读数或开关状态（如禁止 `AUD_12.36V.wav`）。
4. **同源场景不跨集**：录音随对应题目绑定 `image_id` 和 `scene_group_id`，严禁同一 `scene_group_id` 的录音同时出现在 `dev` 与 `eval_test`。

---

## 2. 音频格式说明（暂定，待契约确认）

- **本地录制存档暂定建议**：`16kHz / 16-bit / 单声道 WAV (PCM)`，或保留无损原声后统一转码。
- **尚未锁死的接口事项**：前端浏览器 `MediaRecorder` 常见输出为 `WebM/Opus`，与后端 ASR 常用的 `16kHz 单声道 PCM` 分片存在封装差异。最终传输格式、分片长度及转码由谁负责，**须等一号位与三号位在 `docs/INTERFACES.md` 中正式确认**。

---

## 3. 入库质检标准（每条录音均须核查）

| 质检项 | 对应字段 | 合格标准 |
| :--- | :--- | :--- |
| 可正常解码 | `qc_decodable` | 常见播放器与程序可正常读取，无文件损坏 |
| 无首尾截断 | `qc_no_truncation` | 开头第一个字与结尾最后一个字（尤其是单位/语气词）完整 |
| 无过长静音 | `qc_no_excess_silence` | 开头、结尾空白尽量不超过 1 秒，句中无异常长时间停顿 |
| 无削波爆音 | `qc_no_clipping` | 无明显喷麦、破音或盖过人声的背景底噪 |
| 与文本一致 | `qc_text_exact_match` | 实际说出的内容与对应 `prompt_text` 完全一致，未漏改方位/否定词/单位 |

---

## 4. Joe 试录快速上手卡（1 分钟一键质检与入库）

把录好的 5 条优先调试音（`AUD-DEV-001.wav`、`AUD-DEV-003.wav`、`AUD-DEV-005.wav`、`AUD-DEV-009.wav`、`AUD-DEV-012.wav`，推荐 `16kHz / 16-bit / 单声道 标准 PCM WAV`）放进 `datasets/audio_samples/dev/human_recorded/` 后，在项目根目录复制以下任意一条命令即可：

```powershell
# 1）单条快速质检（录完一条马上核查格式、静音、爆音与命名）
python datasets\audio_samples\audio_intake.py --check --file datasets\audio_samples\dev\human_recorded\AUD-DEV-001.wav

# 2）批量质检 dev 调试集（只读检查，打印中文汇总表）
python datasets\audio_samples\audio_intake.py --check --split dev

# 3）质检通过后一键生成 audio_manifest.json 与 audio_manifest.csv（仅基于真实存在的 WAV，绝不伪造）
python datasets\audio_samples\audio_intake.py --check --generate-manifest --split all

# 4）运行工具离线自测（全在系统临时目录执行，绝不在 dev/ 或 eval_test/ 留假音频）
python datasets\audio_samples\test_audio_intake.py
```

**注意事项**：
- 脚本会自动拦截：① 含答案/读数/ON/OFF 等非无语义文件名；② 非 16kHz/16-bit/单声道或带非 PCM 扩展头（如 `WAVE_FORMAT_EXTENSIBLE` / IEEE Float）的 WAV；③ 全零/全静音或同批重复 SHA-256 复用同一录音；④ 误将 `tts_synthetic` 放入 `eval_test`。
- 开头/结尾静音 `> 1.0s`（过长空白）、`< 0.1s`（疑似切头切尾）或满幅削波 `> 0.1%` 会在中文摘要表中标出提醒。
- 生成清单时，所有通过质检的真实录音默认标记 `review_status: "pending_review"` 与 `qc_text_exact_match: null`，请人工听一遍确认一字不差后再改为 `verified` 并关联题目清单 `audio_id`。
