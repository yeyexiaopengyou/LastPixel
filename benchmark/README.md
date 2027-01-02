# LastPixel Benchmark

从仓库根目录启动 `python -m uvicorn communication.server:app --host 127.0.0.1 --port 8000`，打开 `http://127.0.0.1:8000/app/` 的 Benchmark 页。页面自动从 `GET /api/benchmark` 读取 `benchmark/results/latest.json`。点击两组按钮切换图表。手动导入或查看模拟示例后，可点刷新项目报告恢复。

## 六档预算对照

页面同时加载两份独立报告。latest.json 保留之前的 10 KB 在线试跑，tiers.json 展示各预算档的流量。两次测量的模型设置不同，流量数值可能不同。离线档位的准确率为 null。20 KB 与 50 KB 属于扩展实验，不能计入正式 10 KB 指标。

从仓库根目录运行以下命令可复验流量。首次命令需要一个尚不存在的输出目录。

```sh
python -m benchmark.run_benchmark --split eval_test --budgets-kb 1,2,5,10,20,50 --out tmp/tiers-check
python -m benchmark.publish_report tmp/tiers-check --tiers --output tmp/tiers-preview.json
```

每档重新建会，60 题共享 40 个会话。主动取图会话按实际扣账成功的切片统计，被拒的请求不计入。核对汇总后可用第二条命令省略 --output 来更新 benchmark/results/tiers.json。不要发布逐题原始文件。

## 复现与更新

- 本机按钮调用 `POST /api/benchmark/offline`，只接受同源回环请求。固定离线执行 60 道文字题，报告仅供当次页面查看，不覆盖已发布数据。无模型时不计算准确率。
- 等效离线命令为 `python -m benchmark.run_benchmark --split eval_test --out tmp/my-run`。输出目录必须尚不存在。在线使用 --live 前必须另行确认费用与数据权限，并配置 VLM 和 OCR。普通 CLI 没有本次受控实验的请求上限，勿未经授权重复运行。
- 全部推理结束后，使用 `python -m benchmark.publish_report tmp/my-run --output tmp/preview.json` 离线评分。支持单个 records.jsonl 所在目录或按图片分子目录。默认省略 --output 时原子更新项目 latest.json。仅发布双组完整、账本校验通过的汇总。原始记录、密钥和答案不得放入公开目录。
- 现有发布结果是非正式视觉双组试跑。文字输入，不发录音。每道题只按参考答案和明确列出的变体去除首尾空白后严格匹配，未答计入分母。依赖题共享前题会话，字节按每个会话最终累计值统计。主动组为网关扣账，整图组为编码字节。未计语音或端到端性能。正式统计仍使用 summarize.py 的独立准入与评分流程。
- 验证脚本为 `python -m tools.check_benchmark_page`，需要本机 Edge 和 Playwright。

## 真实数据与测试核对（2026-12-31 晚 Tester 复核）

- **真实全量清单只读校验通过**：`datasets/images/manifest.json`、`images/questions.json`、`audio_samples/audio_manifest.json` 及对应 CSV 三件套均 exit 0、**0 错误**。当前为 **26 图**（6 dev / 20 eval_test）、**72 题**（12 dev / 60 eval_test）、**53 条真人录音**（5 dev / 48 eval_test）；有 **19 条 `W_QUESTION_WITHOUT_AUDIO`**（eval_test 12 题、dev 7 题尚无录音），这是如实覆盖缺口，不是校验错误，也未伪造通过覆盖。JSON 与 CSV 逐角色加载后除空值表示外逐字段一致。
- `python benchmark\selftest.py` 已纳入上述真实全量清单只读核验：**164/164 通过**（其余 163 项仍全是合成夹具反例）。`python -m pytest tests/test_benchmark_project_audit.py` **14 项通过**：验证真实 `run_benchmark.prepare` 的 eval_test 60 题/20 图/40 会话与 dev 12 题/6 图/8 会话、无离线评分字段进入推理行；`publish_report.aggregate/publish` 对更多坏账本/错来源/错会话根/越权字段拒绝；真实 60 题可发布到 `tmp`；已提交 `latest.json` 仅含聚合且各字节数在 10,240B 内。
- 用本地 `tmp/eval60_1231/` 的 120 条原始记录调用 `publish_report.aggregate` 独立重算，结果与已提交 `benchmark/results/latest.json` **完全相等**（active 1/60、whole_image 1/60；未答 59/57；两组 sessions=40；执行模式 configured）。原始逐题记录/答案不进入公开目录。
- 当前全量真实清单的公开校验报告：`results/validate_datasets_full_json.json`、`results/validate_datasets_full_csv.json`。历史 `validate_datasets_images_*` 仍保留（用空白题/录音模板只验图片清单）。

## 下文为历史夹具说明

## 1. 目录与文件

```text
benchmark/
├─ README.md                      本文件
├─ run_benchmark.py               真实数据集视觉双对照离线/受控在线跑批（非正式）
├─ publish_report.py              仅发布 60 题双组完整账本的聚合汇总到 latest.json
├─ score_dev.py                   仅 dev 的离线严格匹配审计（不得进入推理路径）
├─ validate_data.py               数据防泄漏/一致性校验器（JSONL/JSON/CSV，离线）
├─ summarize.py                   逐题记录 → 汇总统计（离线、可复算）
├─ eval_fields.py                 split / audio_source↔input_audio_source / 合成来源 的共享字段映射
├─ eval_inputs.py                 清单 → 评测输入记录（inference-safe，不含答案）桥接
├─ selftest.py                    一键自测（实跑校验器+汇总器+桥接+全部夹具）
├─ fixtures/                      全部标记 synthetic_fixture=true / non_formal=true
│  ├─ readings_gold.json          5 类读法金标准 + 3 组误纠反例（各 2 条）
│  ├─ anomaly_cases.json          异常与并发“检查清单”（11 条，仅清单未执行）
│  ├─ stats_plan.jsonl            统计真实性反例：计划 10 题
│  ├─ stats_records.jsonl         统计真实性反例：12 条尝试记录
│  ├─ dataset_clean/              校验器应通过的 JSONL 清单夹具（images/questions/audio=5/5/5）
│  ├─ dataset_csv_clean/          同一份干净清单的 CSV 版（模板列名 + 夹具标记列）
│  ├─ dataset_leak/               校验器应拦截的泄漏 JSONL 夹具（6/9/7 行）
│  ├─ validator_regressions.json  #106 的 14 条 + #174 的 19 条 + #271 的 8 条 = 41 条校验反例，另 5 条正控
│  ├─ summary_guard_cases.json    #106 的 37 条 + #174 的 20 条 + #271 的 2 条 = 59 条汇总反例
│  ├─ bridge_guard_cases.json     eval_inputs 桥接回归 5 条（冲突拒绝/严格布尔/标记保留/正控）
│  ├─ formal_exclusion/           audio.included_in_formal_stats=false 的 JSON 与 CSV 双格式清单
│  ├─ audio_disk_duplicate/       磁盘真实文件 SHA256 同内容查重夹具（占位字节，不是可播放录音）
│  └─ audio_path_escape/          越界 ../outside 与非标准 extra/ 目录夹具（占位字节；非法路径绝不读盘）
└─ results/                       selftest.py 输出（夹具+真实清单核验）及 non_formal 视觉试跑汇总
   ├─ latest.json                  已发布 60 题非正式视觉双组汇总（仅聚合，无答案/逐题标识）
   ├─ selftest_report.json        164 项检查明细、实跑命令、环境与边界说明
   ├─ validate_clean.json         干净 JSONL 夹具：ok=true，退出码 0
   ├─ validate_leak.json          泄漏夹具：ok=false，退出码 1，27 个错误覆盖 11 类错误码
   ├─ validate_csv_clean.json     CSV 干净夹具：ok=true，退出码 0，5/5/5
   ├─ validate_datasets_blank_json.json / _csv.json   datasets/ 空白模板：ok=true，0 错误，3 条空清单警告
   ├─ validate_datasets_images_json.json / _csv.json  当前已入库 images 清单只读校验：26 张、0 错误、2 条空清单警告
   ├─ validate_datasets_full_json.json / _csv.json    当前真实全量三清单只读校验：26 图 / 72 题 / 53 录音，0 错误，19 条缺录音警告
   ├─ validate_audio_disk_duplicate.json              磁盘同内容录音：E_AUDIO_CONTENT_DUPLICATE，exit 1
   ├─ validate_audio_path_escape.json                 非法/越界路径不读盘：仅合法行 hashed=1、skipped=2，exit 1
   ├─ summary_fixture_selftest.json                   夹具模拟统计场景（非正式）
   ├─ eval_inputs_fixture.jsonl                       5 条评测输入夹具（无参考答案字段）
   └─ outside_scope_baseline.json                     #106 修复前范围外文件哈希快照（保留不动）
```

`results/` 里 `validate_*` 与 `summary_fixture_*` 等是夹具/真实清单的校验输出（不是成绩）；`latest.json` 是已发布的非正式视觉试跑汇总，也不是正式验收或语音端到端成绩。任何数字都不能引用为正式实验成绩。

## 2. 复现命令（Windows PowerShell，零额外依赖）

本机已用 `python`（3.14.3，仅标准库）跑通，无需 `pip install`。

```powershell
cd "D:\我的保存\香江黑客松——正式项目"

# 一键自测：生成 results/selftest_report.json，末行“自测通过：164/164 项全部通过”，退出码 0
python benchmark\selftest.py

# 单独跑：干净 JSONL 夹具应通过（exit 0）
python benchmark\validate_data.py --images benchmark\fixtures\dataset_clean\images.jsonl --questions benchmark\fixtures\dataset_clean\questions.jsonl --audio benchmark\fixtures\dataset_clean\audio.jsonl --out benchmark\results\validate_clean.json

# 单独跑：干净 CSV 夹具应通过（exit 0；CSV 模板列名、bool/int/JSON 单元格可读）
python benchmark\validate_data.py --images benchmark\fixtures\dataset_csv_clean\images.csv --questions benchmark\fixtures\dataset_csv_clean\questions.csv --audio benchmark\fixtures\dataset_csv_clean\audio.csv --out benchmark\results\validate_csv_clean.json

# 单独跑：现存 datasets/ 空白 JSON 模板应通过（exit 0；0 错误、3 条 W_EMPTY_MANIFEST、计数 0/0/0）
python benchmark\validate_data.py --images datasets\images\manifest.template.json --questions datasets\images\questions.template.json --audio datasets\audio_samples\audio_manifest.template.json --out benchmark\results\validate_datasets_blank_json.json

# 单独跑：现存 datasets/ 空白 CSV 模板应通过（exit 0；同上）
python benchmark\validate_data.py --images datasets\images\manifest.template.csv --questions datasets\images\questions.template.csv --audio datasets\audio_samples\audio_manifest.template.csv --out benchmark\results\validate_datasets_blank_csv.json

# 只读校验当前已入库 images 清单（26 张；均 exit 0、0 错误、2 条 W_EMPTY_MANIFEST）
python benchmark\validate_data.py --images datasets\images\manifest.json --questions datasets\images\questions.template.json --audio datasets\audio_samples\audio_manifest.template.json --out benchmark\results\validate_datasets_images_json.json
python benchmark\validate_data.py --images datasets\images\manifest.csv --questions datasets\images\questions.template.csv --audio datasets\audio_samples\audio_manifest.template.csv --out benchmark\results\validate_datasets_images_csv.json

# 单独跑：泄漏夹具应被拦截（exit 1；这是预期失败，27 个错误、11 类码）
python benchmark\validate_data.py --images benchmark\fixtures\dataset_leak\images.jsonl --questions benchmark\fixtures\dataset_leak\questions.jsonl --audio benchmark\fixtures\dataset_leak\audio.jsonl --out benchmark\results\validate_leak.json

# 单独跑：磁盘真实文件 SHA256 查重反例（exit 1；E_AUDIO_CONTENT_DUPLICATE）
python benchmark\validate_data.py --images benchmark\fixtures\audio_disk_duplicate\images.jsonl --questions benchmark\fixtures\audio_disk_duplicate\questions.jsonl --audio benchmark\fixtures\audio_disk_duplicate\audio.jsonl --out benchmark\results\validate_audio_disk_duplicate.json

# 单独跑：#271 非法/越界路径不得读盘（exit 1；仅合法 AUD-DEV-083 被哈希，skipped_unsafe_path=2）
python benchmark\validate_data.py --images benchmark\fixtures\audio_path_escape\inner\images.jsonl --questions benchmark\fixtures\audio_path_escape\inner\questions.jsonl --audio benchmark\fixtures\audio_path_escape\inner\audio.jsonl --out benchmark\results\validate_audio_path_escape.json

# 单独跑：#271 eval_inputs 导出入口也按录音清单所在目录做磁盘 SHA256 查重并阻断（exit 1，不生成输出）
python benchmark\eval_inputs.py --images benchmark\fixtures\audio_disk_duplicate\images.jsonl --questions benchmark\fixtures\audio_disk_duplicate\questions.jsonl --audio benchmark\fixtures\audio_disk_duplicate\audio.jsonl --out benchmark\results\eval_inputs_disk_duplicate_should_be_empty.jsonl

# 单独跑：夹具模拟统计汇总（必须带 --fixture-selftest，输出仍标非正式）
python benchmark\summarize.py --plan benchmark\fixtures\stats_plan.jsonl --records benchmark\fixtures\stats_records.jsonl --fixture-selftest --out benchmark\results\summary_fixture_selftest.json

# 单独跑：清单校验通过后导出评测输入记录（只含推理安全字段，不含答案）
python benchmark\eval_inputs.py --images benchmark\fixtures\dataset_clean\images.jsonl --questions benchmark\fixtures\dataset_clean\questions.jsonl --audio benchmark\fixtures\dataset_clean\audio.jsonl --out benchmark\results\eval_inputs_fixture.jsonl
```

退出码约定：`0` 通过；`1` 校验发现问题（`validate_data.py` / `eval_inputs.py` 清单不通过或标记冲突拒绝导出）或自测有失败项；`2` 输入/用法错误，或**正式模式下拒绝夹具输入**。

## 3. 数据校验器 `validate_data.py`

输入三份清单：`images`、`questions`（必填）、`audio`（可选）。**同时支持 JSONL、JSON 数组/带行数组的对象、CSV**。CSV 首行是表头（与 `datasets/*.template.csv` 同列名），每行一个对象；只有表头的 CSV 就是 0 行空白模板。CSV 单元格按字段类型还原：`true/false/null`、整数、JSON 数组/对象；`relative_path`/`audio_source` 等模板别名与 JSON 同样处理。报告写到 `--out`（可选）；不改输入、不回写 `datasets/`。

**规范字段（离线暂定，可被正式契约替换）**

| 清单 | 必填字段 | 关键可选字段 |
| --- | --- | --- |
| images | `image_id`, `filename`, `split`, `source_group_id` | `sha256`, `review_status`, `source`, `is_synthetic`, `synthetic_fixture`, `non_formal`, `included_in_formal_stats` |
| questions | `question_id`, `image_id`, `split` | `audio_id`, `scene_group_id`, `audio_source`/`input_audio_source`, `review_status`, 正式标记字段 |
| audio | `audio_id`, `filename`, `split`, **`question_id`** | `image_id`, `scene_group_id`, `source`/`audio_source`, `relative_path`, `sha256`, `is_synthetic`, `synthetic_audio`, `synthetic_fixture`, `non_formal`, `included_in_formal_stats` |

`split` 规范值：`dev` / `test` / `debug`。已兼容 Engineer 草模板的写法（只读模板）：对象带 `items`；`eval_test` 自动视为 `test`；images 的 `scene_group_id → source_group_id`、`raw_filename_sender_only → filename`；audio 的 `relative_path → filename`（相对路径优先于 `filename`，两者同时给出也都会逐个校验）；questions 的 `audio_source` 与 audio 的 `source`/`audio_source` 统一映射（冲突报 `E_AUDIO_SOURCE_CONFLICT`）。

**#174 + #271 复审修复的规则（本次新增/收紧）**

- **严格布尔校验（P1）**：`is_synthetic`、`synthetic_audio`、`synthetic_fixture`、`non_formal`、`included_in_formal_stats`、`counts_as_formal`、`counts_in_formal_stats` 等布尔字段只能是 JSON `true`/`false`（CSV 由 `_csv_cell` 还原为 bool）或缺失/null；字符串 `"true"`/`"false"` 一律 `E_INVALID_BOOLEAN`。`E_FORMAL_MARKER_CONFLICT` 拦同一行正标记（included/counts）与排除标记（non_formal/synthetic_fixture/is_synthetic/synthetic_audio）或正标记彼此 true/false 冲突。
- **文件名白名单收紧（P2）**：白名单之外一律 `E_FILENAME_NOT_ALLOWLISTED`，敏感词表只是额外防线。
  - 图片 stem：`(?:DEV-)?IMG-(?:LAB|PLT|PNL)-[0-9]{2,4}` + `.jpg/.jpeg/.png/.webp/.bmp`（只允许场景代码 LAB / PLT / PNL；编号只认 ASCII 0-9）。
  - 音频 stem：`AUD-(?:EVAL|DEV|DEV-SYN)-[0-9]{3}` + `.wav/.mp3/.ogg/.flac/.m4a`（只允许官方标准编号；`AUD-DEV-SYN-NNN` 为调试合成；`[0-9]` 不再让全角数字 `１２３` 蒙混）。
  - 通过例：`IMG-LAB-01.jpg`、`IMG-PLT-01.jpg`、`IMG-PNL-07.jpg`、`DEV-IMG-LAB-01.jpg`、`AUD-EVAL-001.wav`、`AUD-DEV-001.wav`、`AUD-DEV-SYN-001.wav`。
  - 拦截例：`IMG-ON-01.jpg`、`IMG-OFF-02.jpg`、`AUD-OFF-01.wav`（#174 独立反例）、`48.75V.jpg`、`IMG-LAB-01-left.jpg`、`AUD-LEAK-03-01-left.wav`、中文描述性文件名。敏感词命中仍另报 `E_FILENAME_SENSITIVE_TOKEN`。
- **所有文件名别名都检查且必须一致（P2）**：对 images/audio 同时检查 `filename`、`raw_filename_sender_only`、`relative_path`；任一别名有 `../`/分隔符/盘符等 → `E_FILENAME_UNSAFE_PATH`；任一别名（含整条 relative_path）含答案/敏感词 → `E_FILENAME_SENSITIVE_TOKEN`；任一别名末段不在白名单 → `E_FILENAME_NOT_ALLOWLISTED`；别名末段彼此不一致 → `E_FILENAME_ALIAS_CONFLICT`。安全的 `filename` 不能再掩盖含答案/越界的 `raw_filename_sender_only`。**#271 P2：别名字段必须是字符串或 null；list / dict / int / float / bool（含空 list）等非字符串值一律 `E_FILENAME_ALIAS_INVALID_TYPE`，不再静默忽略。**
- **录音目录结构白名单（P2）**：audio 的 `relative_path` 只允许 `eval_test|test / human_recorded/<file>`（正式）、`dev|debug / human_recorded/<file>`（调试真人）、`dev|debug / tts_synthetic_non_eval/<file>`（调试合成，`source` 须为合成且非正式），否则 `E_AUDIO_PATH_NOT_ALLOWED`。`eval_test/dev/human_recorded/...`、`eval_test/answer-42/...`、`eval_test/human_recorded/extra/...` 均被拦截；敏感词检查覆盖整条路径。旧的 `E_AUDIO_PATH_SPLIT_MISMATCH`、`E_AUDIO_PATH_SOURCE_MISMATCH` 继续保留。images 若另给 `relative_path` 别名，只允许 `<split目录>/raw_images_sender_only/<file>`，否则 `E_IMAGE_PATH_NOT_ALLOWED`。
- **不同 audio_id 不得复用同一录音文件（P1）**：对 `relative_path`/`filename` 做规范化（分隔符、`.`/`..`、大小写、相对/绝对可比较），任一 `audio_id` 指向同一路径/同一纯文件名 → `E_AUDIO_FILE_DUPLICATE`。同一 WAV 路径、仅 `.wav/.WAV` 大小写不同、绝对路径 vs 相对路径、纯文件名 vs relative_path 全部会被拦。
- **内容哈希查重（P1）**：audio 行可带 `sha256`（非法 → `E_AUDIO_SHA256_INVALID`；与磁盘实际不一致 → `E_AUDIO_SHA256_MISMATCH`）。`build_report`/CLI 还会把录音清单所在目录作为基准，对磁盘真实存在的录音文件计算 SHA256（`validate(..., audio_base_dir=...)` 可直接传）。**任一来源（清单 sha256 或磁盘文件哈希）相同且属于多个 audio_id → `E_AUDIO_CONTENT_DUPLICATE`**，不依赖文件名不同。占位夹具 `audio_disk_duplicate/` 的两个 `.wav` 是相同字节的合成占位（不是可播放录音），只用于磁盘哈希回归。
- **非法/越界路径绝不读取磁盘（#271 P2）**：磁盘 SHA256 只在**全部路径校验已通过**后才执行——先完成文件名字符串格式、别名类型/一致性、白名单/敏感词、目录布局与 split/source 归属检查；再将候选路径 `resolve` 后确认仍在 `audio_base_dir`（录音清单所在目录）之内（符号链接/junction 解析后越出根目录也拒绝）。任何非法或越界路径都会跳过且不 `is_file()`/不 `open()`：计入 `stats.audio_disk_files_skipped_unsafe_path` / `audio_disk_files_skipped_outside_root`。夹具 `audio_path_escape/` 的 `../outside/...` 与 `dev/human_recorded/extra/...` 两条违规路径 `hashed=0`（仅同清单合法的 `AUD-DEV-083` 被哈希，`hashed=1`、`skipped_unsafe_path=2`）；自测另用 junction 验证“格式/布局合法但解析到根外”时 `skipped_outside_root=1`、`hashed=0`。
- **题目↔录音严格一对一、双向回指**（#106 已修）：`E_AUDIO_QUESTION_MISSING`、`E_AUDIO_QUESTION_MISMATCH`、`E_AUDIO_IMAGE_MISMATCH`、`E_AUDIO_GROUP_MISMATCH`、`E_AUDIO_SHARED_BY_MULTIPLE_QUESTIONS`、`E_AUDIO_UNREFERENCED`、`E_QUESTION_SHARED_BY_MULTIPLE_AUDIO`、`E_AUDIO_SOURCE_CONFLICT`。
- **图片 SHA256 跨集查重**（#106 已修）：`sha256` 必须为 64 位十六进制或 null（否则 `E_IMAGE_SHA256_INVALID`）；同一 `sha256` 同时出现在 dev 与 test → `E_IMAGE_SHA256_CROSS_SPLIT`。
- **同源场景组跨 dev/test**：`E_GROUP_OVERLAP`；另有 `E_IMAGE_ID_CROSS_SPLIT`、`E_QUESTION_SPLIT_MISMATCH`、`E_QUESTION_GROUP_MISMATCH`、`E_AUDIO_SPLIT_MISMATCH`。
- **合成样例不得标为正式统计**：`E_SYNTHETIC_IN_FORMAL`、`E_FIXTURE_MARKED_FORMAL`。`test(eval_test)` 里出现 `source=tts_synthetic` / `is_synthetic=true` / `synthetic_audio=true` 等，或任何行自标 `included_in_formal_stats=true` 直接错误；`dev` 合成来源只暂定允许调试并 `W_SYNTHETIC_IN_DEV`（绝不计正式）；`debug` 同非正式。
- 其他一致性：缺必填字段/非法 split/重复 ID（`E_MISSING_FIELD`、`E_INVALID_SPLIT`、`E_DUPLICATE_*`）、未知引用（`E_UNKNOWN_IMAGE`、`E_UNKNOWN_AUDIO`）。

**报告怎么读**：`ok`、`error_count`、`warning_count`、`errors[]`、`warnings[]`、`checks`（按检查组给出 ok/违规数，新增 `audio_files_unique`、`audio_path_layout_allowed`、`image_path_layout_allowed`、`formal_marker_consistent` 等）、`stats`（数量、`splits`、`source_groups.dev_test_intersection`、`filename_sensitive_hits`、`filename_not_allowlisted_hits`、`filename_alias_conflict_count`、`filename_alias_invalid_type_count`/`_hits`、`audio_paths_checked`、`audio_file_duplicate_count`、`audio_sha256_checked`、`audio_disk_files_hashed`、`audio_disk_files_skipped_unsafe_path`、`audio_disk_files_skipped_outside_root`、`audio_content_duplicate_count`、`invalid_boolean_count`、`formal_marker_conflict_count`、`image_sha256_checked` 等）、`synthetic_fixture`/`non_formal`、`inputs`（路径与 sha256）、`rules`（白名单正则、别名规则、目录布局、严格布尔字段）。**空清单只代表未覆盖**：会有 `W_EMPTY_MANIFEST` 告警，不能把 `ok=true` 当数据齐全。

本次实跑：干净 JSONL 夹具 `ok=true`、0 错误（5/5/5，检查 10 个文件名，sha256 检查 5 张）；CSV 干净夹具 `ok=true`、0 错误（5/5/5）；泄漏夹具 `ok=false`、退出码 1、27 个错误覆盖 11 类码：`E_GROUP_OVERLAP`、`E_FILENAME_SENSITIVE_TOKEN`、`E_FILENAME_NOT_ALLOWLISTED`、`E_QUESTION_SPLIT_MISMATCH`、`E_AUDIO_SPLIT_MISMATCH`、`E_AUDIO_SHARED_CROSS_SPLIT`、`E_AUDIO_SHARED_BY_MULTIPLE_QUESTIONS`、`E_AUDIO_QUESTION_MISMATCH`、`E_AUDIO_IMAGE_MISMATCH`、`E_SYNTHETIC_IN_FORMAL`、`E_UNKNOWN_IMAGE`；`datasets/` 现存空白 JSON 与 CSV 模板均 `ok=true`、0 错误、3 条 `W_EMPTY_MANIFEST`（0/0/0）。**当前已入库 `datasets/images/manifest.json` 与 `manifest.csv`（配空白题/录音模板）只读校验都是 26 张、0 错误、2 条 `W_EMPTY_MANIFEST`、exit 0**。**真实全量三份清单**（`images/manifest.json`、`images/questions.json`、`audio_samples/audio_manifest.json` 及 CSV）只读校验均 exit 0、0 错误：26 图 / 72 题 / 53 录音、19 条 `W_QUESTION_WITHOUT_AUDIO`，JSON 与 CSV 逐字段一致（详见顶部“真实数据与测试核对”）。磁盘同内容夹具 `validate_data.py` exit 1、1 条 `E_AUDIO_CONTENT_DUPLICATE`、`audio_disk_files_hashed=2`、`audio_sha256_checked=0`；**#271 起 `eval_inputs.py` CLI 同样 exit 1、stderr 报 `E_AUDIO_CONTENT_DUPLICATE`、不生成导出文件**（同内容合法 WAV 独立复现通过）。`audio_path_escape/` exit 1：`hashed=1`（仅合法行）、`skipped_unsafe_path=2`、`skipped_outside_root=0`、`content_duplicate=0`；junction 越出根目录用例 `hashed=0`、`skipped_outside_root=1`；全角数字编号 `AUD-DEV-１２３.wav` → `E_FILENAME_NOT_ALLOWLISTED`。

## 4. 夹具里有什么

- **`readings_gold.json`**：5 条数值/型号读法金标准 `12.36V → 十二点三六伏`、`-0.05 A → 负零点零五安`、`3.30 V → 三点三零伏`、`STM32F103 → S T M 三二 F 一零三`、`CH02 → C H 零二`；含原答案字面量、保护不变量、禁止示例（只约束送入 TTS 的文本，不是听感验收）。
- **误纠保护**：`左/右`、`有/没有`、`伏/毫伏` 三组各 2 条；`expected_corrected_text == raw_transcript`、`changed=false`。
- **`anomaly_cases.json`**：11 条待执行检查清单（`checklist_only_not_executed`，**尚未对任何生产代码执行**）。
- **`stats_plan.jsonl` + `stats_records.jsonl`**：10 道计划题、12 条尝试记录；含正确/错误/拒答/超时/重试、合成来源与 mock 各 1 条应隔离、缺失观测、非网关账本反例。期望值见 5.3。
- **`dataset_clean/` 与 `dataset_csv_clean/`**：同一份通过夹具的 JSONL / CSV 两种写法（5 图/5 题/5 录音，全部 synthetic_fixture 占位；使用收紧后合法的 `IMG-LAB/PLT/PNL`、`AUD-EVAL/DEV/DEV-SYN` 编号）；CSV 使用模板列名并带 `synthetic_fixture/non_formal/included_in_formal_stats` 夹具列与模板中的 `relative_path`。
- **`dataset_leak/`**：应被拦截的泄漏夹具（敏感文件名、跨集同源组、split 错配、共用录音、合成进正式、未知引用等）。
- **`validator_regressions.json`**（41 条反例 = #106 的 14 条 + #174 的 19 条 + #271 的 8 条，另 5 条正控）：原有 14 条覆盖录音归属、路径、哈希、字段别名冲突；#174 新增 19 条覆盖不同 ID 复用同一录音（同路径/大小写/相对绝对/纯文件名，清单 sha256 同内容）、字符串伪布尔、正式标记冲突、`IMG-ON-01.jpg`/`IMG-OFF-02.jpg`/`AUD-OFF-01.wav`、`raw_filename_sender_only` 掩盖答案或 `../`、图片/录音别名冲突、`eval_test/dev/human_recorded/...`、`eval_test/answer-42/...`、多夹一层目录、images 路径子目录；**#271 新增 8 条**覆盖 audio.filename=list、images.raw_filename_sender_only=int/dict/空 list、audio.relative_path=bool、audio.filename=float、全角数字文件名 `AUD-DEV-１２３.wav`、`../outside/...` 越界路径。正控含 `DEV-IMG-LAB-01.jpg`、`AUD-EVAL-001.wav`/`AUD-DEV-001.wav`/`AUD-DEV-SYN-001.wav`、标准路径和“别名一致”正控。
- **`summary_guard_cases.json`**（59 条反例，文件级 `synthetic_fixture/non_formal=true`；#106 的 37 条 + #174 的 20 条 + #271 的 2 条）：内部 base 行故意写成 formal-looking（`non_formal=false`、`split=eval_test`、`included_in_formal_stats=true`、`counts_*=true`）来测正式模式严格白名单；这些仍是夹具构造，不是实测、不是成绩。覆盖见 5.3。
- **`bridge_guard_cases.json`**（5 条，文件级 `synthetic_fixture/non_formal=true`）：eval_inputs 桥接回归——全 formal 标记正控；跨组成行 `included=true` 与 `included=false` 冲突必须拒绝导出；字符串伪布尔（`is_synthetic:"true"`、`included_in_formal_stats:"false"`）拒绝导出；`synthetic_audio=true` 必须保留为排除标记。
- **`formal_exclusion/`**：同一份 formal-looking 清单的 JSON 与 CSV 双格式夹具，仅 audio 行写 `included_in_formal_stats=false`（image/question 不写该标记，避免混淆为冲突）；供 `eval_inputs` → plan/record → summarize 全链路回归，证明 JSON/CSV 都不能计入正式正确率。
- **`audio_disk_duplicate/`**：两个不同 `audio_id`/路径/合法文件名的 `.wav` 占位文件内容字节相同（内容不是真实录音、不可播放），供磁盘 SHA256 查重与“单条文件不误报”回归。
- **`audio_path_escape/`**：清单 `inner/audio.jsonl` 含 3 条录音：`../outside/AUD-DEV-081.wav`（解析到基准根目录外的同字节占位文件）、`dev/human_recorded/extra/AUD-DEV-082.wav`（非标准目录布局的根内占位文件）、`dev/human_recorded/AUD-DEV-083.wav`（合法根内文件）。供“非法/越界路径跳过且绝不读盘，只哈希合法行”的回归；三个 `.wav` 均为合成占位字节，不是真实录音。

## 5. 汇总器 `summarize.py`：输入、口径、字段

### 5.1 输入记录（离线暂定字段；正式事件名待三号位契约）

- **plan 每行**：`run_batch`、`data_version`、`condition_id`、`question_id`、`input_mode`（voice/text）、`budget_bytes`、`included_in_evaluation`（默认 true），以及正式标记（`included_in_formal_stats` / `counts_as_formal` / `counts_in_formal_stats`、`non_formal`、`synthetic_fixture`、`is_synthetic`、`synthetic_audio`、`audio_source` 等）。一次调用只接受同一 `run_batch`/`data_version`。
- **records 每行**：同上的 `run_batch`/`data_version`/`condition_id`/`question_id`/`input_mode`，加 `final_attempt`(bool，必填)、`attempt_no`、`outcome`（`correct`/`wrong`/`abstain`/`timeout`/`null`）。
- **任务唯一键是 `(condition_id, question_id)` 二元组**（#174/#271 P1）：内部 `plan_index`、尝试分组、去重、超预算/恰好触限/合规计数全部使用二元组；`condition_id::question_id` 拼接串仅用于报告展示，可能碰撞（`("A::B","Q")` 与 `("A","B::Q")` 都显示 `A::B::Q`），但不得再参与任何内部去重/分组/计数。`task_accuracy.task_ids_by_outcome`、`latency.*.observed_task_ids`、免手操 `numerator_task_ids`、`budget.over_budget_task_ids`/`exactly_at_limit_task_ids`、独立审计 `task_id`、`tasks_with_only_excluded_records`、anomalies `task_id` 输出展示串；同时新增 `budget.over_budget_task_keys`、`exactly_at_limit_task_keys`、`independent_audit.over_budget_task_keys` 输出二元组（`["A::B","Q"]`）以区分碰撞展示串。同一道题在 A/B 两个条件下是两个任务，不再按 question_id 去重。
- **正式模式（不加 `--fixture-selftest`）＝严格白名单（#106 + #174 已修）**：输入里只要出现任何 `synthetic_fixture=true` 仍直接 exit 2 拒绝。除此之外，**每一行都必须显式满足**，字段缺失、写字符串冒充布尔、标记冲突、别名冲突一律排除，不默认放行：
  - plan 行：`split ∈ {eval_test, test}`、`non_formal=false`、`synthetic_fixture=false`、`is_synthetic` 不得为 true（字符串伪布尔 → `plan_invalid_boolean`）；不得用合成 `source`；**`included_in_formal_stats` 必须严格为 `true`**（缺失、false、字符串 `"true"`/`"false"` 都 → `plan_marked_not_formal`）；`counts_as_formal` / `counts_in_formal_stats` 若给出必须严格为 `true`，false 或字符串 → `plan_marked_not_formal`。不满足则**整题排除**，计入 `record_accounting.plan_rows_excluded_by_formal_whitelist` 与 `records_for_excluded_plan_tasks`，并写 `PLAN_EXCLUDED_NOT_FORMAL_WHITELIST` 异常。
  - records 行：`split ∈ {eval_test, test}`、`non_formal=false`、`synthetic_fixture=false`、`is_synthetic=false`、`execution_mode=live`、`record_kind=live_measurement`；语音题 `input_audio_source=human_recorded`；**`input_mode` 必须与 plan 的 `input_mode` 完全一致**，否则 → `input_mode_conflict`（直接排除该记录，不再只记异常仍计分），并写 `INPUT_MODE_MISMATCH` 异常；**`included_in_formal_stats` 必须严格为 `true`**（缺失/false/字符串 → `marked_not_formal`）；`counts_as_formal` / `counts_in_formal_stats` 若给出必须严格为 `true`。`audio_source` 是 `input_audio_source` 的兼容别名：只写 `audio_source=human_recorded` 可以；两个都写必须一致，否则 `audio_source_conflict` 排除；`audio_source=tts_synthetic` / `is_synthetic=true` / `synthetic_audio=true` / 缺字段 / `non_formal=true` 或缺 / `split=dev` 或缺 → 全部进 `record_accounting.excluded_by_reason`，不进正式分子分母。
  - 典型排除原因：`split_missing`、`split_not_formal`、`non_formal_not_false`、`synthetic_fixture_not_false`、`is_synthetic_not_false`、`synthetic_source`、`audio_source_conflict`、`non_human_input_audio`、`mock_execution`、`not_live_measurement`、`not_live_execution`、`marked_not_formal`、`input_mode_conflict` 等。
  - plan 被正式白名单整题排除时，其记录仍做一次记录级排除分类并计入 `excluded_by_reason`（同时仍计入 `records_for_excluded_plan_tasks`）——因此 `included_in_formal_stats=false` 的音频经 `to_plan_row`/`to_record_base` 传入时，plan 排除计数和 record 的 `excluded_by_reason.marked_not_formal` 都可见。
  - 报告顶层 `formal_whitelist`（规则与适用范围）、`task_identity`（任务标识说明）与 `record_accounting.formal_whitelist_applied`。**任何被排除行都不计入 `planned/attempted/correct/scored`；字段缺失不会静默变成 true。**
- **夹具自测模式（`--fixture-selftest`）**：要求每行 `synthetic_fixture=true` 且 `non_formal=true`，输出仍标 `synthetic_fixture=true`/`non_formal=true`。`fixture_role=simulated_formal` 的行才模拟“纳入”；合成来源（`is_synthetic=true` 或 `synthetic_audio=true` 或 `input_audio_source/audio_source` 为 `tts_synthetic`）与 `execution_mode=mock` 永远排除，并分原因计数。

**其他记录字段**

- `timings`：`tts_request_to_first_valid_chunk_ms`、`answer_complete_to_first_audible_ms`、`end_to_end_total_ms`（毫秒，缺失写 `null` 或不写，**不填 0**）。`tts.requested`、`tts.first_valid_chunk_received` 用于耗时有效性闸门与“无首包”计数。
- `ledger`：`source` 必须为 `gateway_ledger`；`image_charged_bytes`（视觉实扣）、`speech_charged_bytes`（语音实扣，单列；缺失 `null`）。不读文件大小/Base64 长度；`source=file_size_estimate` 或其它来源被忽略并记异常 `LEDGER_SOURCE_NOT_GATEWAY`。
- `interaction`：`manual_edit`、`manual_confirm`、`manual_box_select`、`keyboard_typed`、`human_takeover`、`text_fallback`、`browser_tts_fallback`（bool），`voice_only_clarification_events`（int）。
- `term_evaluation`：`text_stage` 必须为 `asr_before_manual_edit`；`terms[]` 每项 `{term_id?, reference, recognized}`（`recognized=null` 表示该术语缺失观测）。
- 每条可另带 `note`；计划外记录、重复 `final_attempt=true`、未知 outcome、非法耗时值、未知账本来源、超预算等都会写入 `anomalies[]`，不会静默消失。

### 5.2 指标口径（全部 **暂定，待团队确认**）

1. **任务准确率**：按 plan 的每个 `(condition_id, question_id)` 计划题去重，取 `final_attempt=true` 的最终尝试；重试保留不重复入分母。`overall`/`by_condition` 输出 `planned / attempted / correct / wrong / abstain / timeout / missing / scored`、`missing_detail`、`task_ids_by_outcome`（复合任务标识）。三个率：`accuracy_all_planned = correct/planned`、`accuracy_attempted = correct/attempted`、`accuracy_scored = correct/scored`。拒答、超时、缺失暂定不计正确；缺失不填 0。
2. **术语 CER**：`CER = (S + D + I) / 参考术语总字符数`；字符级 Levenshtein，S/D/I 回溯确定性；规范化仅 Unicode NFC；只取人工改写前 ASR 文本；`recognized:null` 的术语不进分子分母、单列缺失，`cer=null` 当无观测。
3. **耗时三口径绝不混算，且先过首包有效闸门（#106 已修）**：三个对象各自读自己的字段；**取任何耗时前必须先确认** `最终尝试有终态` 且 `outcome != timeout` 且 `tts.requested=true` 且 `tts.first_valid_chunk_received=true`。无首包（`false`）、首包标记缺失、`tts` 块缺失、`requested!=true`、`timeout` 的记录即使把耗时填成 `0ms` 也**一律剔除，不计入 `observed_n`、中位、P95、min、max**，仍保持缺失；并写异常 `TIMING_IGNORED_NO_VALID_FIRST_CHUNK` 或 `TIMING_IGNORED_TERMINAL_FAILURE`。仅当首包显式为 true 时 0ms 才可作为观测值（不是无条件禁 0）。`missing_detail` 会给出 `no_first_chunk` / `first_chunk_state_missing` / `tts_state_missing` / `tts_not_requested` / `terminal_timeout_no_latency` 等原因。`no_first_chunk_n` 只计口径①且仅对 `tts.requested=true 且 first_valid_chunk_received=false` 的已计分最终尝试。

   | JSON 键 | 记录字段 | 暂定起止 |
   | --- | --- | --- |
   | `ttfa_tts_request_to_first_valid_chunk` | `tts_request_to_first_valid_chunk_ms` | 同一进程单调钟：发起 TTS 请求 → 首块有效音频；另报 `no_first_chunk_n` |
   | `ttfa_answer_complete_to_first_audible` | `answer_complete_to_first_audible_ms` | 答案生成完成 → 实际可听首段发声（独立计时） |
   | `end_to_end_total` | `end_to_end_total_ms` | 任务发起 → 最终播报/终态（独立计时） |

   每个对象：`observed_n`、`missing_n`、`missing_detail`、`median`、`p95`、`min`、`max`、`observed_task_ids`（`condition_id::question_id`）、`first_chunk_state_required`；中位数奇数取中、偶数取平均，`p95` 为 nearest-rank 升序第 `ceil(0.95*n)` 个不插值。无观测 → `median/p95=null`。
4. **免手操完成率两定义分列**：分母都是纳入评测的语音计划题数（含失败/拒答/超时/缺失）。
   - `strict_no_manual_action`：正确，且 `manual_edit / manual_confirm / manual_box_select / keyboard_typed / human_takeover / text_fallback` 全部显式为 false；纯语音澄清与浏览器 TTS 兜底不算手操。
   - `no_keyboard_typing`：正确，且 `keyboard_typed=false` 且 `text_fallback=false`；允许点击确认、框选、纯语音澄清。
   正确题缺交互字段：不计入分子、单列 `correct_tasks_with_missing_interaction_observation`，不推定 false。`event_counts` 另列八类事件任务数；`numerator_task_ids` 使用复合任务标识。
5. **账本实扣字节与独立预算审计（#106 + #174 + #271 已修）**：`image_bytes` 与 `speech_bytes` 各自输出 `observed_n / missing_n / sum / min / max / median / missing_detail`；只取最终尝试中 `ledger.source=gateway_ledger` 的数值；`speech_bytes` 单列，不计入 10,240B 视觉预算。`image_bytes` 等描述性合计仍只对有终态且计分的最终尝试求和（缺失不填 0）。
   - **预算上限校验独立于答题终态**：`ledger_charged_bytes.budget` 的 `over_budget_n / over_budget_task_ids / exactly_at_limit_n / exactly_at_limit_task_ids / max_image_charged_bytes` 纳入 `outcome=null/timeout/未知` 的最终尝试；`max_image_charged_bytes` 取所有最终尝试的网关视觉实扣观察值；任意 `image_charged_bytes > plan.budget_bytes` **或 > 项目硬上限 10240B（`absolute_visual_budget_cap_bytes`，即使 plan 填得更大）** 一律记超预算并写 `OVER_BUDGET_IMAGE_BYTES` 异常。**#174 起超预算/恰好触限/合规任务身份都是 `(condition_id, question_id)`：同一道题 A、B 两条件均实扣 10241B → `over_budget_n=2`、`at_or_below_limit_n=0`、`over_budget_task_ids=["A-Voice::Q-GUARD-01","B-Voice::Q-GUARD-01"]`（旧版仅按 question_id 去重会少算为 1 超预算 + 1 合规）。#271 进一步用二元组做内部 key：`(A::B,Q)` 与 `(A,B::Q)` 两个任务均实扣 10241B 时仍是 `over_budget_n=2`、`at_or_below_limit_n=0`，`over_budget_task_keys=[["A::B","Q"],["A","B::Q"]]`；两者都 10240B 时 `exactly_at_limit_n=2`、`at_or_below_limit_n=2`。**
   - **独立审计 `budget.independent_audit`**：遍历**全部纳入尝试**（含 `final_attempt=false` 被重试替代的、无终态/超时的），输出 `observed_attempts_n`、`over_budget_attempts_n`、`over_budget_attempts[]`（含 `task_id=condition_id::question_id`、`condition_id`、`question_id`、`attempt_no`、`final_attempt`、`outcome`、`bytes`、`budget`、`over_budget`）、`over_budget_task_ids`（展示串）与 `over_budget_task_keys`（二元组集合）；只要网关视觉实扣超预算就写异常，不因没有终态而跳过。超预算属于违规告警，不改变既有统计分母。
   - `budget` 还给出 `limit_bytes_values`、`at_or_below_limit_n`、`missing_ledger_n`、`over_budget_task_keys`、`exactly_at_limit_task_keys`，以及 `task_identity` 说明。

其他顶层字段：`report_schema`、`mode`、`synthetic_fixture`、`non_formal`、`notice`、`metric_status`、`run_batch`、`data_version`、`record_accounting`、`formal_whitelist`、`task_identity`、`anomalies`、`pending_team_decisions`、`inputs.sha256`。

### 5.3 夹具自测应达到的数值（**synthetic_fixture，非正式**）

| 项目 | 夹具复算结果 |
| --- | --- |
| 任务准确率计数 | planned 10 / attempted 9 / correct 5 / wrong 1 / abstain 1 / timeout 1 / missing 2 |
| 三个准确率 | all_planned **0.5**；attempted **5/9**；scored **0.625** |
| 任务 id | 结果列表为 `D-Voice::Q-SYN-01` 等复合标识（同一题多条件不再撞 id） |
| 术语 CER | 参考 28 字符，S=2 D=1 I=2，CER=**5/28**；8 术语有观测、1 缺失、1 条无标注 |
| TTFA① 发起 TTS→首块 | n=7, missing=3, median **850ms**, p95 **950ms**, no_first_chunk_n=1 |
| TTFA② 答案完成→发声 | n=7, missing=3, median **1250ms**, p95 **1400ms** |
| 端到端总耗时 | n=7, missing=3, median **5100ms**, p95 **5600ms** |
| 免手操（严格） | **3/10 = 0.3**；正确且无手改/确认/框选/键盘/接管/文本降级 |
| 免手操（无需键盘） | **4/10 = 0.4**；框选的 Q-SYN-03 可计 |
| 账本实扣（视觉） | **58,128 B**，n=7, missing=3；估算值 2048B 被忽略；0 超预算；2 条恰好 10240B；独立审计遍历 8 条网关尝试、0 超预算 |
| 账本实扣（语音，单列） | **323,000 B**，n=7, missing=3 |
| 重试/隔离/缺失 | 12 条记录→2 条排除（合成来源 1、mock 1）→10 条纳入尝试→9 个最终尝试、1 条被替代；Q-SYN-08 只按最终正确算 1 次；Q-SYN-09 未被合成记录填成正确；Q-SYN-10 有记录无终态算缺失 |
| 数据质量异常 | `MISSING_TERMINAL_OUTCOME`(D-Voice::Q-SYN-10)、`LEDGER_SOURCE_NOT_GATEWAY`(D-Voice::Q-SYN-07) |

**`summary_guard_cases.json` 的 59 条反例分别验证**（全部是合成夹具，结果不引用为成绩）：
- **正式白名单（#106 P1）**：`non_formal=true` / 缺失 / 字符串 `"false"`；`split=dev` / 缺失；`synthetic_fixture` 缺失或 true（true 整批 `InputProblem`）；`is_synthetic` 缺失 / true / 字符串 `"false"`；`audio_source` 与 `input_audio_source` 冲突、别名单独为 `tts_synthetic`、来源缺失；`execution_mode=mock`、`record_kind` 非 live_measurement、`counts_as_formal=false`；plan 的 `split=dev`/缺失、`non_formal=true`/缺失、`synthetic_fixture` 缺失/true。正控：显式 formal 行计 1；只写 `audio_source=human_recorded` 或两别名同值均可计入；`split=test` 可计入。
- **正式白名单（#174 P1 新增 17 条）**：record 的 `included_in_formal_stats=false` / 缺失 / 字符串 `"true"` / `"false"` → `marked_not_formal`；`counts_as_formal=false` / 字符串 `"true"`、`counts_in_formal_stats` 字符串 `"false"` → `marked_not_formal`；`synthetic_audio` 字符串 `"true"` → `synthetic_source`；`input_mode` 为 text 或缺失（plan=voice）→ `input_mode_conflict`；plan 的 `included_in_formal_stats=false` / 缺失 / 字符串 `"true"`、`counts_as_formal=false`、`counts_in_formal_stats` 字符串 `"true"` → `plan_marked_not_formal`；plan `is_synthetic`/`synthetic_audio` 字符串 `"true"` → `plan_invalid_boolean`（planned=0、records_for_excluded_plan_tasks=1）。**所有被排除记录均 attempted=0 / correct=0，并进入 `excluded_by_reason`。**
- **耗时（#106 P1）**：无首包却填 0ms → 三口径 `observed_n=0`、median/P95=null、原因 `no_first_chunk`、异常×3；首包标记缺失→`first_chunk_state_missing`；tts 块缺失→`tts_state_missing`；timeout 填 0ms→`terminal_timeout_no_latency` 不计；正控：首包 true 的 800/1200/5000ms 正常计；边界正控：首包显式 true 的 0ms 才可作为观测值。
- **预算（#106 P1）**：无终态但网关实扣 10241B → `budget.over_budget_n=1`、`over_budget_task_ids=["D-Voice::Q-GUARD-01"]`、`independent_audit.over_budget_attempts_n=1`、异常 `MISSING_TERMINAL_OUTCOME` + `OVER_BUDGET_IMAGE_BYTES`，字节合计仍 null/observed_n=0；恰为 10240B 的无终态记录不误报超预算；被重试替代的非最终尝试 10241B → 最终尝试预算统计仍 0，但独立审计必须检出 1；plan 预算被填成 999999 时 10241B 仍触发 10240B 硬上限；2048B 正控无违规异常。
- **预算（#174 P1 新增 3 条，A/B 多条件）**：A、B 两条件同题 Q-GUARD-01 均实扣 10241B → `over_budget_n=2`、`over_budget_task_ids=["A-Voice::Q-GUARD-01","B-Voice::Q-GUARD-01"]`、`at_or_below_limit_n=0`、`independent_audit.over_budget_attempts_n=2`；A 10241B / B 10240B → 超预算=1（A）、`exactly_at_limit_n=1`（B）、`at_or_below_limit_n=1`；A/B 都 10240B → `exactly_at_limit_n=2`、`at_or_below_limit_n=2`、独立审计超预算 0。
- **预算（#271 P1 新增 2 条，展示串碰撞）**：`(condition_id="A::B", question_id="Q")` 与 `(condition_id="A", question_id="B::Q")` 的展示串都为 `A::B::Q`。两者均实扣 10241B → `over_budget_n=2`、`at_or_below_limit_n=0`、`independent_audit.over_budget_attempts_n=2`、`over_budget_task_ids=["A::B::Q","A::B::Q"]`（展示串碰撞但列表仍有 2 项）、`over_budget_task_keys=[["A::B","Q"],["A","B::Q"]]`、`independent_audit.over_budget_task_keys=[["A","B::Q"],["A::B","Q"]]`；两者均 10240B → `exactly_at_limit_n=2`、`at_or_below_limit_n=2`、`exactly_at_limit_task_keys=[["A::B","Q"],["A","B::Q"]]`。

另有反例保护：不加 `--fixture-selftest` 对旧夹具跑汇总 → exit 2 且报 `synthetic_fixture`；空计划/空记录 → 各率/中位/P95/CER/免手操率/账本合计均为 `null` 而非 `0`。

### 5.4 清单 → 评测输入记录（`eval_inputs.py`，P2 模板衔接 + #174 P1 正式资格传递 + #271 P1 导出磁盘查重）

`validate_data.py` 通过后，`eval_inputs.build_eval_inputs(images, questions, audio, *, audio_base_dir=None)` / `python benchmark\eval_inputs.py` 把三份清单导出为逐题一行、只含推理安全字段的评测输入 JSONL（schema `lastpixel.benchmark.eval_input.v0.1`）。**#271 P1：`build_eval_inputs` 必须把 `audio_base_dir` 传给 `vd.validate(..., audio_base_dir=...)`；CLI 默认取 `--audio` 清单所在目录（与 `validate_data.py` 完全一致，也支持 `--audio-base-dir` 显式指定）**，因此导出入口与独立校验入口执行同一份磁盘真实文件 SHA256 查重：两个不同文件名、内容相同的合法 WAV 会让 CLI 退出 1、stderr 含 `E_AUDIO_CONTENT_DUPLICATE` 且不生成输出文件。**不导出** `reference_answer`、`acceptable_variants`、`answer_type`、`expected_unit`、`numeric_tolerance`、`abstention_expected`、`key_terms_for_cer`、`evidence_region_note`、`grading_rule_note` 等离线评分字段。

| 评测输入字段 | 清单来源 | 规则 |
| --- | --- | --- |
| `question_id` | questions.question_id | 原样 |
| `image_id` | questions.image_id | 原样 |
| `split` | questions.split | `eval_test → test`，其余原样 |
| `scene` / `scene_group_id` / `turn_order` / `depends_on_question_id` / `prompt_text` / `review_status` | questions 同名字段 | 原样；`scene_group_id` 缺失回退 images.source_group_id；缺失为 null |
| `audio_id` | questions.audio_id | 空串/null → null |
| `input_audio_source` | questions.audio_source / audio.source | **统一为小写 `input_audio_source`**；两边冲突清单校验会报 `E_AUDIO_SOURCE_CONFLICT`；无录音为 `none_yet` |
| `audio_path` | audio.relative_path / audio.filename | 有录音为相对路径；无录音 null |
| `input_mode` | audio_id 是否已挂录音 | 有录音 `voice`；无录音 `text` |
| `synthetic_fixture` / `non_formal` / `synthetic_audio` | question/image/audio 各字段聚合 | 严格三态：任一组成行 true → true；全部组成行显式 false → false；缺失/混合缺失 → null（不伪造成 false） |
| `is_synthetic` | input_audio_source 或组成行的 is_synthetic / synthetic_audio | 布尔 |
| `included_in_formal_stats` / `counts_as_formal` / `counts_in_formal_stats` | question/image/audio 各同名字段 | **严格三态布尔；完整保留所有排除标记**：任一组成行显式 false → false；全部给出且 true → true；未给出 → null；同一字段 true/false 并存或正标记 true 与排除标记 true 冲突 → **拒绝导出** |
| `formal_exclusion_markers` | 上述聚合结果 | 显式列出 `included_in_formal_stats=false`、`non_formal=true`、`synthetic_audio=true` 等（只读审计说明，不代替字段本身） |

- `to_plan_row(eval_input, *, run_batch, data_version, condition_id, budget_bytes=10240, included_in_evaluation=True)`：生成 `summarize.py` 的 plan 行，原样带 `split`、来源、`synthetic_fixture`/`non_formal`/`synthetic_audio`/`is_synthetic`/`included_in_formal_stats`/`counts_as_formal`/`counts_in_formal_stats` 和 `formal_exclusion_markers`（**不再用 `is True` 把缺失/字符串压成 false**）。
- `to_record_base(eval_input, *, run_batch, data_version, condition_id)`：生成 record 的清单侧公共字段（含 `input_audio_source`、`split`、三态标记与 `formal_exclusion_markers`）；runner 仍需追加真实观测 `attempt_no`、`final_attempt`、`execution_mode`、`record_kind`、`outcome`、`timings`、`tts`、`ledger`、`interaction`、`term_evaluation`。正式记录须 `execution_mode=live`、`record_kind=live_measurement` 且 `included_in_formal_stats=true` 才能进正式白名单。
- `build_eval_inputs` 在发现组成行标记冲突时返回 `ok=false`、`row_count=0`、`errors` 含 `E_FORMAL_MARKER_CONFLICT`（命令行 exit 1），**拒绝导出**；清单校验失败（含 `E_INVALID_BOOLEAN`、录音复用、路径/别名错误、**磁盘同内容 `E_AUDIO_CONTENT_DUPLICATE`** 等）同样拒绝导出。
- 自测核对：`dataset_clean`（JSONL）与 `dataset_csv_clean`（CSV）导出的 5 条评测输入**逐字段完全一致**（含 `input_audio_source`/`audio_path`/`split`/`is_synthetic` 与三态标记），不含任何评分字段；`datasets/` 空白 JSON 与 CSV 模板导出 0 条且 `ok=true`；用 `to_plan_row` + `to_record_base` 接入 `summarize` 夹具模式得到 planned=5 / attempted=1 / correct=1。**`formal_exclusion/` 的 JSON 与 CSV 双格式**校验通过、各导出 1 条完全一致的 eval input 且 `included_in_formal_stats=false` 被保留；接入 summarize 正式模式后 planned=0/attempted=0/correct=0、`plan_rows_excluded_by_formal_whitelist={"plan_marked_not_formal":1}`、`excluded_by_reason={"marked_not_formal":1}`；即使把 plan 误改成 included=true，record 仍被排除并写 `excluded_by_reason.marked_not_formal=1`。`bridge_guard_cases.json` 5 条：全 true 正控导出 1 行且标记全保留；跨行 true/false 冲突拒绝导出；两个字符串伪布尔拒绝导出；`synthetic_audio=true` 被保留为排除标记。**#271 新增：`eval_inputs_271_cli_and_api_block_disk_hash_duplicate_export` 验证 CLI 与 `build_eval_inputs(..., audio_base_dir=...)` 都对 `audio_disk_duplicate/` 返回 `ok=false`/exit 1/无输出文件，`error_count` 与 `validate_data.py` 一致；合法 WAV 独立复现中同内容导出被阻断，改成不同内容后可正常导出 2 条。**

## 6. 还等谁定稿（本脚本不能代替拍板）

- **三号位 `docs/INTERFACES.md`（尚未交付）**：音频容器/编码/分片、ASR/TTS 事件与错误码、取消与终态、TTFA 计时点、网关账本字段与缓存扣费规则、最终 `session_id/turn_id/seq` 键。本目录字段名只是离线占位，契约到达后要重映射并复测。
- **四号位 / Developer**：读法的分组与逐字风格、热词表与误纠策略、`VoiceTranscript` 正式字段；`receiver/speech/` 生产代码与真实接口测试尚未开始，异常清单只是清单。#174 中的两项语音 P2（Unicode 连字符型号读法、`WAVE_FORMAT_EXTENSIBLE` 有效位深）属于 Developer/语音核心，**不在本次 benchmark 修改范围内**。
- **团队拍板口径**：拒答/超时/缺失计分与单位换算容差；术语 CER 的标注范围与规范化；TTFA 三口径的起止事件/时钟/失败是否纳入；免手操两定义措辞、分母与浏览器兜底是否算手操；缓存命中按账本实扣规则；`dev` 是否允许合成调试（本脚本暂允许并告警）；正式记录由谁、在哪一步写入 `split/non_formal/synthetic_fixture/is_synthetic=false`、`included_in_formal_stats=true` 等白名单字段；能否统一把 `counts_as_formal` / `counts_in_formal_stats` 当作必填（本脚本现为“若给出必须 true”）。
- **Joe / Engineer 真实素材**：当前真实清单为 **26 图**（6 dev + 20 eval_test，均 pending_review）、**72 题**（12 dev + 60 eval_test）、**53 条真人录音**（5 dev + 48 eval_test）；所以 eval_test 还差 12 题录音、dev 还差 7 题，共 19 条 `W_QUESTION_WITHOUT_AUDIO`（真实覆盖缺口，非校验错误；JSON/CSV 均 0 错误且逐字段一致）。录音按 `datasets/audio_samples/README.md` 的 `AUD-EVAL-001` / `AUD-DEV-001` / `AUD-DEV-SYN-001` 标准编号，`validate_data.py` 会用清单目录解析 `relative_path` 并做磁盘 SHA256 查重。**本次未修改 `datasets/`。**
- **真实服务与听感**：云端 ASR/TTS 账号、配额、首包与真实延迟、断网/浏览器兜底、模型是否真的把负号/尾零/型号读对——全部未验证；读法金标只断言文本，**没有做 TTS 听感验收**。

本次交付未调用任何付费（或免费）语音 API，未写密钥，未修改 `benchmark/` 以外任何文件，未创建 Git 仓。
