# Communication Gateway（三号位专属领地）

- **职责**：FastAPI + WebSocket 主网关，负责精确到 1 字节的 `10KB = 10,240 Bytes` 扣费账本、超预算硬拒绝、视觉切片缓存、音频/状态路由，以及外部 VLM / ASR / TTS 环境变量密钥读取与超时降级兜底。
- **唯一契约**：所有跨模块数据交互严格遵守 `docs/INTERFACES.md`。

## 四号位 Agent 联调入口

`communication/agent_bridge.py` 把网关会话接到 `receiver.decision.SessionExplorer`（VLM/OCR、记忆、多轮规划、诚实拒答）。网关仍独占 RegionPacket / 账本 / Sender。

- `POST /api/sessions/{session_id}/agent/explore`
  - 请求：`{"text": "右上角第三个仪表的电压是多少？"}`，或直接传完整 `VoiceTranscript`（`{"transcript": {...}}`）；可选 `pointer_hint`、`manual_bbox`、`copilot_confirmed`、`max_rounds`、`reset_memory`。
  - 响应：`AgentResult`（`status`、`final_reveal`、`answer_text`、`confidence`、`rounds`、`progress_hints`、`latency_ms`、`reveal_request` 等）。
  - 最终揭晓：把响应中的 `reveal_request` POST 到 `/api/sessions/{session_id}/reveal`，网关会补 TTS 与 Ground Truth，返回公共 `FinalReveal`。
- WebSocket：发送 `{"type": "AgentExplore", "text": "..."}`；服务端在后台任务中运行探索，实时推送 `ProgressHint`，最后推送 `AgentResult`。运行期间发送 `{"type": "BargeIn"}` 会取消当前探索（返回 `status="aborted"` 的 `AgentResult`），`BargeInAck.agent_interrupted` 表示是否命中运行中的探索。
- **Copilot**：`copilot_confirmed=false` 时返回 `status="copilot_confirmation_required"` 与 `proposed_request`（`copilot_confirmed=false` 的候选 RegionRequest），前端据此画推荐框；确认后以 `{"text": "确认", "copilot_confirmed": true}` 或仅 `{"copilot_confirmed": true}` 再调用，网关复用缓存的候选与原问题，不再重新定位，确认后的请求才进入网关账本。
- **预算耗尽续跑**：仅限创建时声明 `experiment=true` 的实验会话，须传 `confirmed_by`（click 或 voice）。`additional_budget_bytes>0` 时调用 `/budget/topup`，再用同一问题、`reset_memory=false` 调 `agent/explore`；同会话记忆保留，按新账本继续。
- **澄清后续问**：把 `clarification_candidates` 中选中的 label（如 `"电压表A"`）作为下一次 `agent/explore` 的 `text`；四号位按标签消解到该对象并只请求它的区域。
- **答案与定位**：`answer_text` 可为“数字 + 模式”（如 `12.36V，DC 模式`）；首轮定位器在内存副本上叠加 3×3 编号网格，读者调用仍用原始 crop。
- `GET /api/health` 的 `agent` 字段展示 VLM/OCR provider/model 与 `configured`（本地 Ollama 无需 Key；远程 Key 只显示 `api_key_configured`，不泄露原文）。

启动：

```powershell
.venv\Scripts\python.exe -m uvicorn communication.server:app --host 127.0.0.1 --port 8000
```

延迟自测（需服务已启动）：

```powershell
.venv\Scripts\python.exe tests\measure_agent_latency.py --base-url http://127.0.0.1:8000 --runs 3
```

注意：`SessionExplorer` 在首次 agent 请求时懒加载 `.env` 配置并复用；修改 `.env` 后需重启网关进程。

## 联调实测（本机参考值）

环境：RTX 5070 Laptop 8GB；`qwen3-vl:4b-instruct`（Q4_K_M，Ollama `127.0.0.1:11434`）；RapidOCR CPU；10KB 预算；`voice_mode=mute`（TTS 由前端浏览器兜底，不纳入 agent 延迟）。

| 场景 | 问题 | 轮次 | 结果 | agent 延迟（warm） |
| :--- | :--- | ---: | :--- | ---: |
| `electronics_lab_01` | 右上角第三个仪表的电压是多少？ | 1 | `answered` 12.36V，DC 模式，confidence 0.95 | 5.09 s |
| `equipment_nameplate_01` | 设备的额定功率是多少？ | 1 | `no_new_evidence` → `abstained` | 7.90 s |
| `industrial_panel_01` | 哪个开关处于断开状态？ | 1 | `answered` OFF，confidence 0.94 | 4.73 s |

- 同一 electronics_lab 问题的**冷启动**（先 `ollama stop` 卸载模型）8.23 s，**热** 5.40 s。
- 在 `VLM_API_KEY` 设置占位值（本地 Ollama 忽略 Authorization）时 `/api/health` 显示 `api_key_configured=true`，同一问题 6.93 s；**真实远程 API Key 未在本次联调中提供，故远程网络延迟未测**。
- `POST /reveal`（`voice_mode=mute`）约 38 ms，`ground_truth_image_base64` 正常填充；无 TTS Key 时 `audio_base64=null`，由前端浏览器 TTS 兜底。
- 实测显示：真实低清缩略图上 VLM 可能把 12.36 误读为 22.36；crop 内 OCR 也可能先选中旁边的“20V/5V”标签。融合层通过“OCR `alternatives` 与 VLM 数值一致”以及“嵌套证据框（IoU 低但包含）算 0.75 空间一致性”解决该冲突；`12.36 V` 与 OCR 的 `12.36` 按数字+兼容单位视为一致。
- 同区域重复请求且未提高清晰度时，`SessionExplorer` 返回 `no_new_evidence` 并停止，避免缓存命中后无效循环（nameplate 场景即此诚实拒答）。
- **预算续跑实测**：1024B 会话初始 used=967/remaining=57，先返回 `additional_budget_required`（abstained，建议 +1743B）；`/budget/topup` +4096B 后同题重跑，`answered` 12.36V，DC 模式，confidence 0.9295，1 轮。
- **澄清续跑实测**：预置“电压表A/电压表B”两个重叠对象，首次 `clarification_required`；回复 `"电压表A"` 后按标签消解并只请求 A 区域，`answered` 12.36V，DC 模式，confidence 0.9533，1 轮（3.69 s）。
- **网格定位**：首轮 3×3 编号网格与 reader 原图分离；真实 `electronics_lab_01` 场景仍正常定位并回答。
