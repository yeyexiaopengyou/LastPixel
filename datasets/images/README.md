# LastPixel 图像与题目数据集说明（`datasets/images/`）

> **当前真实覆盖量（实时如实披露）**：
> - 正式测试集（`eval_test`）：**20 / 20 张高清原图（`pending_review`，`authorized_original`，暂存于 `eval_test/raw_images_sender_only/` 待移交三号位发送端）**，**60 / 60 道标准题（`pending_review`，题面与离线参考答案已物理隔离；电子实验室 7 图 21 题、设备铭牌 7 图 21 题、工业控制面板 6 图 18 题）**，真人录音 **48 / 60 条（第 1 部分 `001`～`012` + 第 3/4/5 部分 `025`～`060`：31 条 `verified` + 17 条 `pending_review`，仅剩第 2 部分 12 条 `pending_record`）**
> - 调试集（`dev`，另找素材、不计入正式 20 图 / 60 题）：**6 张高清原图（`pending_review`，`authorized_original`，暂存于 `dev/raw_images_sender_only/`）**，**12 道调试题（`pending_review`，覆盖全部 6 张调试图 × 每图 2 题，含 5 条推荐优先试录最小联调问句）**，真人录音 **5 / 12 条（`verified`：`AUD-DEV-001/003/005/009/012`，其余 7 条 `pending_record`）**
> - 正式清单状态：
>   - 图片清单：[manifest.json](manifest.json) / [manifest.csv](manifest.csv)（26 张原图均已计算 SHA-256 并通过防泄漏校验）
>   - 全量推理安全题目清单（供 `benchmark/validate_data.py` 校验，**不含任何参考答案或容差**）：[questions.json](questions.json) / [questions.csv](questions.csv)（72 题 = `dev` 12 + `eval_test` 60，其中 53 题已双向绑定 `dev` 5 条 + `eval_test` 48 条真人录音，其余 19 题 `audio_id=null`、`audio_source=none_yet`）
>   - 分集物理隔离产物：`dev/prompts_inference_only/prompts.{json,csv}`、`eval_test/prompts_inference_only/prompts.{json,csv}`（仅推理安全字段）；`dev/annotations_offline_only/annotations.{json,csv}`、`eval_test/annotations_offline_only/annotations.{json,csv}`（仅离线评分答案与容差，全部标 `pending_review` 待独立复核冻结）
>   - 空白模板（`manifest.template.*`、`questions.template.*`）保持 0 行不变，供夹具/脚本回归使用。

---

## 1. 目录结构与物理隔离规则

为落实原图与答案隔离要求（防止接收端提前看到高清原图、原图路径或标准答案导致评测失效），本目录强制区分 **正式测试集（`eval_test/`）** 与 **调试集（`dev/`）**，且每套集合内部均将「发送端原图」「推理可见题面」「离线评分标注」物理分开存放：

```text
datasets/images/
├── README.md                              # 本说明文档
├── manifest.json / manifest.csv           # 已入库 26 张高清原图清单（pending_review）
├── questions.json / questions.csv         # 全量 72 题推理安全清单（不含答案，供 validate_data.py 校验）
├── manifest.template.json                 # 图片清单空白模板（JSON，真实覆盖量 = 0）
├── manifest.template.csv                  # 图片清单空白模板（CSV 表头，0 条数据）
├── questions.template.json                # 题目与离线评分标注空白模板（JSON，真实覆盖量 = 0）
├── questions.template.csv                 # 题目与离线评分标注空白模板（CSV 表头，0 条数据）
├── eval_test/                             # 【正式测试集】20 图 / 60 题（pending_review，复核后冻结）
│   ├── raw_images_sender_only/            # 仅暂存待移交三号位发送端的高清原图（接收端严禁访问）
│   ├── prompts_inference_only/            # 推理期可见题面 prompts.json / prompts.csv（严禁含答案或容差）
│   └── annotations_offline_only/          # 离线评分专用 annotations.json / annotations.csv（接收端严禁访问）
└── dev/                                   # 【调试集】6 图 / 12 题（不计入正式 20 图 / 60 题）
    ├── raw_images_sender_only/
    ├── prompts_inference_only/            # 推理期可见题面 prompts.json / prompts.csv
    └── annotations_offline_only/          # 离线评分专用 annotations.json / annotations.csv
```

### 硬性防泄漏与隔离铁律

1. **正式集与调试集绝不混用**：`dev/` 调试图必须另外采集或另找，**不占用**正式 20 图 / 60 题配额；平时调热词、调阈值、跑开发最小样例一律只用 `dev/`。
2. **同源场景整组锁定（`scene_group_id`）**：同一台设备、同一拍摄机位、同一场景连拍、原图裁剪版或近重复图，必须赋予相同的 `scene_group_id`，整组归入 `dev` 或 `eval_test` 之一，**禁止任何 `scene_group_id` 跨集出现**。
3. **三区物理隔离**：
   - `raw_images_sender_only/` 中的高清原图仅用于采集整理并按团队流程移交给三号位发送端；正式推理时，接收端严禁读取该目录或原图路径。
   - `prompts_inference_only/` 只放推理所需的无答案字段（`question_id`、`image_id`、`prompt_text`、`audio_id` 等）。
   - `annotations_offline_only/` 存放 `reference_answer`、`acceptable_variants`、`numeric_tolerance` 等离线评分字段，接收端与推理日志严禁读取。
4. **冻结机制**：正式测试集完成复核后记录版本与文件 `sha256` 哈希并冻结，禁止针对测试图硬编码坐标或写死答案。

---

## 2. 场景分配建议与无语义编号规则

### 2.1 三类场景目标分配（建议口径，可按真实素材微调）

| 场景代码 | 中文场景 | 建议正式图数 | 建议正式题数 | 重点考察内容 |
| :--- | :--- | ---: | ---: | :--- |
| `lab` | 电子实验室（万用表、直流电源、示波器、电路板等） | 7 | 21 | 仪表读数、小数与负号、交直流模式、多轮空间指代 |
| `nameplate` | 设备铭牌（额定电压/功率、型号、序列号等） | 7 | 21 | 微小文字、型号字母顺序、前导零、单位前缀 |
| `panel` | 工业控制面板（指示灯、拨动开关、通道编号等） | 6 | 18 | 开关/指示灯状态（有/没有、开/关）、左右方位、多目标澄清 |
| **合计** | **正式测试集（`eval_test`）** | **20** | **60** | **调试集（`dev`）另计，不计入此表** |

### 2.2 无语义编号规则（严禁文件名泄答案）

所有图片文件名、ID、题目 ID 必须使用无语义编号，**严禁在文件名或路径中出现读数、型号、开关状态、方位结论等答案线索**：

| 实体 | 正式集命名格式 | 调试集命名格式 | 禁止的反例 |
| :--- | :--- | :--- | :--- |
| 图片 ID / 文件名 | `IMG-LAB-01.jpg`、`IMG-PLT-01.jpg`、`IMG-PNL-01.jpg` | `DEV-IMG-LAB-01.jpg`、`DEV-IMG-PLT-01.jpg` | ~~`万用表_12.36V.jpg`~~、~~`左边绿灯亮.png`~~ |
| 同源场景组 ID | `SG-EVAL-LAB-01`、`SG-EVAL-PLT-01`、`SG-EVAL-PNL-01` | `SG-DEV-LAB-01`、`SG-DEV-PLT-01` | ~~`3.30V_电源组`~~ |
| 题目 ID | `Q-EVAL-001` ～ `Q-EVAL-060` | `Q-DEV-001` ～ `Q-DEV-NNN` | ~~`Q_电压12点36`~~ |
| 对应录音 ID | `AUD-EVAL-001` ～ `AUD-EVAL-060` | `AUD-DEV-001` ～ `AUD-DEV-NNN` | ~~`录音_CH02开启.wav`~~ |

---

## 3. 来源（`source`）与复核状态（`review_status`）定义

### 3.1 来源标记（严禁合成/调试素材混入正式统计）

- **图片 `source`**：
  - `human_captured`：团队/Joe 真人实拍高清原图（允许进入正式集）
  - `authorized_original`：合规授权/开源可用高清原图（须注明出处，允许进入正式集）
  - `synthetic_or_placeholder`：合成图或临时占位图（**严禁进入正式测试集与正式统计**）
- **题目关联录音 `audio_source`**（与 `datasets/audio_samples/` 保持一致）：
  - `human_recorded`：真人录制语音（允许进入正式统计）
  - `tts_synthetic`：TTS 合成样例（仅限 `dev/` 联调验证，**严禁进入正式统计**）

### 3.2 状态流转（`review_status`）

- `pending_capture`（图片待拍摄/收集）或 `pending_record`（对应录音待录制）
- `pending_review`（已采集/已录入，待核实真实读数、单位容差、防泄漏分组或录音质检）
- `verified`（已完成双人/复核确认，可正式入库并参与冻结评测）

---

## 4. 清单模板使用说明

1. **`manifest.template.json` / `manifest.template.csv`**：记录每张图片的编号、划分（`eval_test` / `dev`）、场景、同源场景组 ID、来源、分辨率、SHA-256 哈希、状态及三号位发送端移交状态。
2. **`questions.template.json` / `questions.template.csv`**：记录每道题的题面与离线评分标注（标准答案、可接受表达、单位/容差、术语 CER 关键词范围、关联 `audio_id`、`audio_source` 与状态）。
   - **重要**：正式拆分导出时，务必把 `inference_safe_fields` 写入 `prompts_inference_only/`，把 `offline_grading_only_fields` 写入 `annotations_offline_only/`，不可将含答案的完整表暴露给接收端。
3. 目录内的 `.keep` 文件仅用于保留空目录结构，**不是真实图片或数据文件**；在真实图片和题目入库后请同步更新 `summary` 中的真实覆盖量，严禁填假数或提前标 `verified`。
