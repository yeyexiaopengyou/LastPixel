# Benchmark 视觉跑批

在仓库根目录运行 `python benchmark/run_benchmark.py --out tmp/dev-preview`，默认使用本地离线网关和 dev 集。输出目录必须尚不存在。可通过 `--datasets` 指定另一份完整 datasets 根目录。

- `records.jsonl` 逐题记录两种条件的累计与新增字节。同图独立题各开会话，依赖题沿用原会话。断链、分叉、跨图引用、越界或账本倒退时中止，保留已有记录用于诊断。
- `benchmark_report.json` 统计主动探索网关账单，`whole_image.json` 统计传统整图编码长度。按每个会话最终值取中位数，不重复累加追问。两份均可单独导入 Benchmark 页。当前前端把所有非正式报告统一标作合成夹具，实际来源见 JSON 的 source 字段。
- 仅发送推理题面，未加载答案、未发送录音。未测准确率和时延保持空值。正式评测仍须独立复核、冻结、离线判分，再按 summarize.py 的正式白名单汇总。
- `--live` 允许本机配置的真实模型，可能产生费用。另加 `--url` 会向指定网关上传原图和题面，仅跑主动探索。须先取得数据传输和费用授权。远程服务不提供整图识别接口。未验证真实模型或公网。

## 2026-12-31 验证记录

本地 6 图 12 题，8 会话，24 条记录。主动探索中位 3,116 B，整图编码中位 9,647 B。无识别模型，双方有效答案均为 0。eval_test 仅校验 20 图、60 题、40 个会话分组，未做推理。

运行 `python -m pytest -W error -q tests/test_benchmark_runner.py`。4 项覆盖依赖、会话复用、提示词隔离、重复写入和预算异常。进程内临时放宽上限 1 B 时，10,241 B 反例按预期失败，原实现全部通过。未更改原工作区的清单、媒体和队友代码。

## 2026-12-31 晚 · Tester 复验补充

- **真实全量清单只读校验**（`validate_data.py`）：`datasets/images/manifest.json`、`images/questions.json`、`audio_samples/audio_manifest.json` 及对应 CSV 三件套均 exit 0、**0 错误**。当前 **26 图 / 72 题（12 dev + 60 eval_test）/ 53 条真人录音（5 dev + 48 eval_test）**；**19 条 `W_QUESTION_WITHOUT_AUDIO`**（eval_test 12 题、dev 7 题尚无录音，是真实覆盖缺口，不是校验错误）。JSON 与 CSV 逐角色加载后语义一致（`None` 与 CSV 空串按等价处理）。
- **`python benchmark\selftest.py`：164/164 通过**。新增 `validate_datasets_full_real_json_csv_zero_errors_read_only` 只读核验真实三份清单，其余 163 项为原有合成夹具反例。
- **`python -m pytest tests/test_benchmark_project_audit.py`：14 passed**。覆盖真实 `run_benchmark.prepare`：eval_test 60 题/20 图/40 会话、dev 12 题/6 图/8 会话、推理行不含任何离线评分字段；`publish_report.aggregate/publish` 拒绝额外坏账本/错来源/错会话根/错字段/越界字节并以原子替换保留旧输出；真实 60 题发布仅写 `tmp_path`；已提交 `latest.json` 只含聚合、各字节在 10,240B 内。
- **发布结果独立重算**：用本地 `tmp/eval60_1231/` 的 120 条原始记录调用 `publish_report.aggregate`，结果与已提交 `benchmark/results/latest.json` **完全相等**（active 1/60、whole_image 1/60；未答 59/57；两组 sessions=40；execution_mode=configured）。逐题记录和答案未进入公开目录。
- **全量 Python 回归**（进程内用占位 `ASR_API_KEY`/`TTS_API_KEY` 以满足配置加载，未读取真实密钥）：**238 passed、3 skipped、109 subtests passed，0 failed**。
- Tester 本轮未修改 `datasets/`、`receiver/speech/`；其余助手并发改动的 `receiver/`、`frontend/` 文件不属于本测试补充的范围。
