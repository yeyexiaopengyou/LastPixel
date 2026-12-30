# Joe 照读录音清单（`recording_checklist.md`）

> **当前真实进度**：正式测试集题面已起草 **60 / 60 条**（录音已完成 **0 / 60 条**，`pending_record`）｜调试集题面已起草 **12 条**（真人录音已完成 **5 / 12 条 `verified`**，其余 7 条 `pending_record`）。所有问句均已基于 26 张高清原图肉眼逐张放大核验，且本文件**不含任何参考答案或容差**，方便 Joe 直接照读。

---

## 一、录前须知与目标格式（暂定）

1. **保存格式（暂定）**：
   - 本地存档暂建议录为 **`16kHz / 16-bit / 单声道 WAV (PCM)`**；如果手机或电脑录音机默认产出 `m4a/wav/mp3`，先保持清晰原音不要压缩，入库时统一核查与转码。
   - **重要提示**：前端实时采音与后端接口的实际封装（例如浏览器 `MediaRecorder` 的 `WebM/Opus` vs `PCM` 分片）**目前暂定未锁死**，须等一号位（前端）和三号位（网关）交付正式接口文档后再最终定型。
2. **录音环境**：尽量在安静室内录制，嘴离麦克风约 15–20 厘米，正常语速（不要刻意放得极慢，也不要含糊连读）；每条录音按下开始后停顿约 0.3 秒再开口，说完停顿约 0.3 秒再结束，避免切头切尾。
3. **文件命名铁律**：只用无语义编号（如 `AUD-DEV-001.wav`、`AUD-EVAL-001.wav`），**千万不要把图片里的答案、读数或开关状态写进文件名**。
4. **先录哪批（强烈建议）**：先录下方标有 **`★优先试录`** 的 **5 条调试集问句**（`AUD-DEV-001`、`AUD-DEV-003`、`AUD-DEV-005`、`AUD-DEV-009`、`AUD-DEV-012`），即可一次性覆盖「直流电源电流读数、万用表读数与单位、铭牌型号字母、左边三档开关、有没有亮灯」5 类核心语音联调场景，让程序先跑通最小闭环；其余调试集与正式集 60 条随后分批录制并严格分开存放。

---

## 二、重读与易混词提醒（开口前扫一眼）

以下 5 类词最容易被语音识别听错或被热词误改，念到时请**稍微咬清、不吞音**：

| 类别 | 易混词 / 难点 | 照读提醒 |
| :--- | :--- | :--- |
| **方位词** | **左 / 右**（左边、右边、左上、右下、从右往左） | “左/右”咬字清楚，避免和前后字粘连 |
| **否定与存在** | **有 / 没有**、**有没有亮**、**有没有插** | 否定词“没、不”不要轻声吞掉 |
| **单位前缀** | **伏 / 毫伏 / 千伏**、**安 / 毫安 / 千安**、**千瓦 / 兆瓦 / 伏安**、**纳秒 / 千赫兹** | 把“毫 / 千 / 兆 / 纳”读清楚，避免“毫伏”被听成“伏” |
| **英文标签与缩写** | `CH2`、`GT1`、`S2`、`AC`、`SN`、`Typ`、`PHASE 2/3`、`GEN. 2`、`AUTO/MAN/DELOAD` | 英文缩写与编号逐个清晰念出，如 `CH2` 念“C H 二”，`GT1` 念“G T 一” |
| **序列号与前导零** | `A/0/M`、`20A`、`START-RUN`、`MODULE OUTPUT` | 保持自然清晰，不要把数字和字母吞并连读 |

---

## 三、录后自检清单（每录完一条打勾）

每条录音入库前，请按以下 6 项快速自检（全部打勾才能标为 `verified`，否则标 `pending_review` 或 `pending_record` 补录）：

- [ ] **能正常播放解码**：文件没有损坏，点开就能听见声音。
- [ ] **没切头切尾**：第一个字和最后一个字（尤其是“吗、伏、安、灯、几”）完整。
- [ ] **没过长空白**：开头和结尾的静音大致在 1 秒以内，中间没有莫名停顿。
- [ ] **音质干净**：没有明显喷麦爆音、电流声或盖过人声的背景杂音。
- [ ] **一字不差**：嘴里读出的话和表格里的「标准问句」完全一致，没有漏掉或改口“左/右/没有/毫伏/千安”。
- [ ] **命名与目录合规**：用的是无语义编号、不含答案，且真人录音放进了对应 `human_recorded/` 目录。

---

## 四、优先录制区：调试集录音清单（`dev/human_recorded/`，共 12 条）

> 调试集独立素材，**绝不计入正式 20 图 / 60 题**。标注 **`★优先试录`** 的 5 条建议最先录制，用于第一时间跑通最小联调闭环。

| 推荐 | 录音编号 (`audio_id`) | 对应题号 | 对应调试图号 | 场景 | 标准问句（直接照读） | 重读/易混词提醒 | 来源 | 状态 | 自检 |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :---: |
| **★优先试录** | `AUD-DEV-001` | `Q-DEV-001` | `DEV-IMG-LAB-01` | 电子实验室 | 这台直流稳压电源标着 CURRENT 的电流显示区现在显示多少安？ | CURRENT、电流、安 | `human_recorded` | `verified` | [x] |
| 调试补充 | `AUD-DEV-002` | `Q-DEV-002` | `DEV-IMG-LAB-01` | 电子实验室 | 同一台直流稳压电源标着 VOLTAGE 的电压显示区现在显示多少伏？ | VOLTAGE、电压、伏 | `human_recorded` | `pending_record` | [ ] |
| **★优先试录** | `AUD-DEV-003` | `Q-DEV-003` | `DEV-IMG-LAB-02` | 电子实验室 | 这台黄色护套万用表屏幕上当前显示的测量读数和单位是多少？ | 万用表、测量读数、单位 | `human_recorded` | `verified` | [x] |
| 调试补充 | `AUD-DEV-004` | `Q-DEV-004` | `DEV-IMG-LAB-02` | 电子实验室 | 屏幕正上方黑色边框上印着的这台万用表型号是什么？ | 上方、万用表、型号 | `human_recorded` | `pending_record` | [ ] |
| **★优先试录** | `AUD-DEV-005` | `Q-DEV-005` | `DEV-IMG-PLT-01` | 设备铭牌 | 这块电机铭牌表格第一行 FRAME 一栏里写着的型号是多少？ | 电机铭牌、FRAME、型号 | `human_recorded` | `verified` | [x] |
| 调试补充 | `AUD-DEV-006` | `Q-DEV-006` | `DEV-IMG-PLT-01` | 设备铭牌 | 同一块铭牌第二行最左边 kW 一栏里标着的额定功率是多少千瓦？ | 最左边、kW、千瓦（防与瓦/马力混淆） | `human_recorded` | `pending_record` | [ ] |
| 调试补充 | `AUD-DEV-007` | `Q-DEV-007` | `DEV-IMG-PLT-02` | 设备铭牌 | 这块互感器铭牌倒数第二行右边 F.W. IMP. KV. 一栏标称的冲击耐压是多少千伏？ | 右边、F.W. IMP. KV.、千伏（咬清“千伏”） | `human_recorded` | `pending_record` | [ ] |
| 调试补充 | `AUD-DEV-008` | `Q-DEV-008` | `DEV-IMG-PLT-02` | 设备铭牌 | 这块互感器铭牌最底行左边标称的热容量是多少伏安？ | 左边、热容量、伏安 | `human_recorded` | `pending_record` | [ ] |
| **★优先试录** | `AUD-DEV-009` | `Q-DEV-009` | `DEV-IMG-PNL-01` | 工业控制面板 | 控制柜面板中上排最左边标着 A、0、M 的三档旋转开关，现在指向哪一档？ | 最左边、三档旋转开关、A/0/M | `human_recorded` | `verified` | [x] |
| 调试补充 | `AUD-DEV-010` | `Q-DEV-010` | `DEV-IMG-PNL-01` | 工业控制面板 | 控制柜门最底部正中间的白色条码贴纸上，LUKE 下方印着的七位资产编号是多少？ | 最底部、正中间、LUKE、七位编号 | `human_recorded` | `pending_record` | [ ] |
| 调试补充 | `AUD-DEV-011` | `Q-DEV-011` | `DEV-IMG-PNL-02` | 工业控制面板 | 画面正中间白色按钮面板顶部标题里，写着的站点编号是什么？ | 正中间、白色按钮面板、站点编号 | `human_recorded` | `pending_record` | [ ] |
| **★优先试录** | `AUD-DEV-012` | `Q-DEV-012` | `DEV-IMG-PNL-02` | 工业控制面板 | 画面正下方黑色读卡器顶部的圆形指示灯现在有没有亮，是什么颜色？ | 正下方、有没有亮、指示灯（咬清“有没有”） | `human_recorded` | `verified` | [x] |

---

## 五、正式测试集录音清单（`eval_test/human_recorded/`，共 60 条）

> **说明**：正式集为 20 张高清原图 × 每图 3 题 = 60 条**真人录音**（`source` 必须为 `human_recorded`，严禁混入 `tts_synthetic`）。全部 60 条已逐行展开，待录制入库后再回填 `datasets/audio_samples/` 录音清单并关联 `audio_id`。

### 5.1 场景一：电子实验室（`IMG-LAB-01` ～ `IMG-LAB-07`，21 条）

| 录音编号 | 题号 | 图号 | 轮次 | 标准问句（照读区） | 易混词提醒 | 来源 | 状态 | 自检 |
| :--- | :--- | :--- | :---: | :--- | :--- | :--- | :--- | :---: |
| `AUD-EVAL-001` | `Q-EVAL-001` | `IMG-LAB-01` | T1 | 画面右下角那台台式数字万用表屏幕上当前显示的读数和单位是多少？ | 右下角、台式数字万用表、读数和单位 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-002` | `Q-EVAL-002` | `IMG-LAB-01` | T2 (承接 Q-EVAL-001) | 右下角这台台式数字万用表屏幕上方左侧印着的设备型号是什么？ | 右下角、左侧、型号 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-003` | `Q-EVAL-003` | `IMG-LAB-01` | T1 | 画面左下角那台直流电源屏幕右边 CH2 通道的 SET 设定电压是多少伏？ | 左下角、右边、CH2、SET、设定电压、伏 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-004` | `Q-EVAL-004` | `IMG-LAB-02` | T1 | 上方示波器屏幕右侧 Meas 测量栏最下面一行，通道 4 的交流均方根电流读数和单位是多少？ | 右侧、Meas、通道 4、交流均方根电流 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-005` | `Q-EVAL-005` | `IMG-LAB-02` | T2 (承接 Q-EVAL-004) | 同一台示波器屏幕右侧 Meas 测量栏第一行，通道 1 的频率读数和单位是多少？ | 右侧、Meas、通道 1、频率、单位 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-006` | `Q-EVAL-006` | `IMG-LAB-02` | T1 | 画面中下方那台直流电源屏幕左侧亮绿灯的 2 号通道，当前实际输出的电压是多少伏？ | 左侧、2 号通道、实际输出、伏 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-007` | `Q-EVAL-007` | `IMG-LAB-03` | T1 | 这台示波器屏幕顶部中间 Horizontal 一栏显示的水平时基每格是多少？ | 顶部、Horizontal、水平时基 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-008` | `Q-EVAL-008` | `IMG-LAB-03` | T2 (承接 Q-EVAL-007) | 屏幕顶部偏右侧 Acquisition 采集栏里显示的存储深度是多少千点？ | 偏右侧、Acquisition、千点 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-009` | `Q-EVAL-009` | `IMG-LAB-03` | T1 | 屏幕左下角 C1 通道卡片里显示的每格垂直电压刻度是多少毫伏？ | 左下角、C1、毫伏（咬清“毫伏”） | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-010` | `Q-EVAL-010` | `IMG-LAB-04` | T1 | 画面右侧这台红色万用表屏幕上当前显示的电压读数和单位是多少？ | 右侧、万用表、电压读数、单位 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-011` | `Q-EVAL-011` | `IMG-LAB-04` | T2 (承接 Q-EVAL-010) | 这台万用表中间黑色旋钮的白色箭头现在指向直流电压区还是电阻区，具体是哪一档？ | 直流电压、电阻、档位（咬清“直流”） | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-012` | `Q-EVAL-012` | `IMG-LAB-04` | T1 | 画面左侧绿色电路板上，集成电路插座正下方白色丝印的单片机型号是什么？ | 左侧、电路板、单片机型号 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-013` | `Q-EVAL-013` | `IMG-LAB-05` | T1 | 画面右侧那台立着的万用表屏幕中央当前显示的数字读数是多少？ | 右侧、万用表、数字读数 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-014` | `Q-EVAL-014` | `IMG-LAB-05` | T2 (承接 Q-EVAL-013) | 右侧这台万用表屏幕正下方、蓝色按键右边印着的型号是什么？ | 右侧、右边、型号 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-015` | `Q-EVAL-015` | `IMG-LAB-05` | T1 | 画面左上角黑色元件盒最上面一排，从右往左数第二个抽屉上写的电阻阻值是多少？ | 左上角、从右往左、电阻阻值（咬清左右） | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-016` | `Q-EVAL-016` | `IMG-LAB-06` | T1 | 画面左侧这台黑色万用表结合旋钮档位，当前测得的直流电压是多少伏？ | 左侧、直流电压、伏 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-017` | `Q-EVAL-017` | `IMG-LAB-06` | T2 (承接 Q-EVAL-016) | 这台黑色万用表左下角印着的设备型号是什么？ | 左下角、型号 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-018` | `Q-EVAL-018` | `IMG-LAB-06` | T1 | 画面右上方那节被测圆柱形电池的左端正极，现在接触的是红色表笔还是黑色表笔？ | 右上方、左端、红色表笔、黑色表笔（咬清左右） | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-019` | `Q-EVAL-019` | `IMG-LAB-07` | T1 | 这台绿色护套万用表屏幕上当前显示的电压读数和单位是多少？ | 绿色护套万用表、电压读数、单位 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-020` | `Q-EVAL-020` | `IMG-LAB-07` | T2 (承接 Q-EVAL-019) | 这台万用表屏幕左侧显示当前处于交流模式还是直流模式？ | 左侧、交流、直流 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-021` | `Q-EVAL-021` | `IMG-LAB-07` | T3 (承接 Q-EVAL-020) | 这台万用表底部最左侧标着 20A 的电流插孔现在有没有插表笔？ | 最左侧、20A、有没有（咬清“最左”和“有没有”） | `human_recorded` | `pending_record` | [ ] |

### 5.2 场景二：设备铭牌（`IMG-PLT-01` ～ `IMG-PLT-07`，21 条）

| 录音编号 | 题号 | 图号 | 轮次 | 标准问句（照读区） | 易混词提醒 | 来源 | 状态 | 自检 |
| :--- | :--- | :--- | :---: | :--- | :--- | :--- | :--- | :---: |
| `AUD-EVAL-022` | `Q-EVAL-022` | `IMG-PLT-01` | T1 | 这块充电桩铭牌左上角 Typ 一栏写着的设备型号是什么？ | 左上角、Typ、型号 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-023` | `Q-EVAL-023` | `IMG-PLT-01` | T1 | 这块铭牌右上角二维码正上方标着的序列号 SN 是多少？ | 右上角、序列号、SN | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-024` | `Q-EVAL-024` | `IMG-PLT-01` | T1 | 铭牌中部三栏充电接口里，最右边 AC 交流接口的最小充电电流是多少安？ | 最右边、AC、最小充电电流、安 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-025` | `Q-EVAL-025` | `IMG-PLT-02` | T1 | 这块黑色铭牌上部二维码右侧第二行，标着 P 的零件号是多少？ | 右侧、第二行、零件号 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-026` | `Q-EVAL-026` | `IMG-PLT-02` | T1 | 铭牌参数表右栏 POST DC Output 下方标着的额定输出电流是多少安？ | 右栏、输出电流、安 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-027` | `Q-EVAL-027` | `IMG-PLT-02` | T2 (承接 Q-EVAL-026) | 铭牌参数表左栏 AC Input 下方的短路电流定额是多少千安？ | 左栏、短路电流、千安（咬清“千安”） | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-028` | `Q-EVAL-028` | `IMG-PLT-03` | T1 | 这块中文电机铭牌左列第一行写着的型号是什么？ | 左列、第一行、型号 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-029` | `Q-EVAL-029` | `IMG-PLT-03` | T1 | 这块电机铭牌左列标着的额定电压是多少伏？ | 左列、额定电压、伏 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-030` | `Q-EVAL-030` | `IMG-PLT-03` | T2 (承接 Q-EVAL-029) | 这块铭牌右列中下方、紧挨着绝缘等级 200 右侧的短物料号是什么？ | 右列、右侧、短物料号 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-031` | `Q-EVAL-031` | `IMG-PLT-04` | T1 | 机背左中部黑底白字小铭牌上写着的设备型号 MODEL 是什么？ | 左中部、铭牌、MODEL | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-032` | `Q-EVAL-032` | `IMG-PLT-04` | T1 | 机背中下部白底电源面板右侧、多针插座正上方第一行标着的直流电源电压是多少伏？ | 右侧、直流电源电压、伏 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-033` | `Q-EVAL-033` | `IMG-PLT-04` | T2 (承接 Q-EVAL-032) | 同一块白底电源面板左侧、黑色保险丝座正上方印着的保险丝额定电流是多少安？ | 左侧、保险丝、安 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-034` | `Q-EVAL-034` | `IMG-PLT-05` | T1 | 这块灰色金属铭牌顶部第二行 Type 一栏写着的设备型号是什么？ | 顶部、Type、型号 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-035` | `Q-EVAL-035` | `IMG-PLT-05` | T1 | 铭牌中部第一行 40000 kVA 工况里，对应中间档位电压 11250 伏的额定电流是多少安？ | 额定电流、安（咬清数字与单位） | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-036` | `Q-EVAL-036` | `IMG-PLT-05` | T1 | 铭牌中部第三行标着的额定功率数值和原铭牌单位是什么？ | 第三行、额定功率、原铭牌单位 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-037` | `Q-EVAL-037` | `IMG-PLT-06` | T1 | 这块互感器铭牌最顶部左侧方框里写着的型号是什么？ | 顶部、左侧、型号 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-038` | `Q-EVAL-038` | `IMG-PLT-06` | T1 | 铭牌倒数第二行右侧标着的额定动稳定电流是多少千安？ | 右侧、动稳定电流、千安（咬清“千安”） | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-039` | `Q-EVAL-039` | `IMG-PLT-06` | T2 (承接 Q-EVAL-038) | 同一块铭牌第四行左侧标着的额定绝缘水平是多少千伏？ | 左侧、额定绝缘水平、千伏 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-040` | `Q-EVAL-040` | `IMG-PLT-07` | T1 | 上方这块主铜牌右上角 MASCH.Nr. 一栏里刻着的六位数字编号是多少？ | 右上角、六位数字编号 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-041` | `Q-EVAL-041` | `IMG-PLT-07` | T1 | 主铜牌中间 AMPERE 电流框里，下排对应半小时运行工况的额定电流是多少安？ | 下排、额定电流、安 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-042` | `Q-EVAL-042` | `IMG-PLT-07` | T2 (承接 Q-EVAL-041) | 主铜牌左下角 K.W. 功率框里，下排对应半小时运行工况的额定功率是多少千瓦？ | 左下角、下排、额定功率、千瓦 | `human_recorded` | `pending_record` | [ ] |

### 5.3 场景三：工业控制面板（`IMG-PNL-01` ～ `IMG-PNL-06`，18 条）

| 录音编号 | 题号 | 图号 | 轮次 | 标准问句（照读区） | 易混词提醒 | 来源 | 状态 | 自检 |
| :--- | :--- | :--- | :---: | :--- | :--- | :--- | :--- | :---: |
| `AUD-EVAL-043` | `Q-EVAL-043` | `IMG-PNL-01` | T1 | 黄色主面板上半区标着 PHASE 3 的那一列，顶部交通指示灯现在亮的是红灯还是绿灯？ | PHASE 3、红灯、绿灯 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-044` | `Q-EVAL-044` | `IMG-PNL-01` | T2 (承接 Q-EVAL-043) | 同一面板上半区标着 PHASE 2 的那一列，中间橙红色数码管显示的数字是多少？ | PHASE 2、数码管 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-045` | `Q-EVAL-045` | `IMG-PNL-01` | T1 | 面板下部 SELECT 按键正上方的红色点阵显示屏里，右侧显示的三位数字是多少？ | 下部、SELECT、右侧、三位数字 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-046` | `Q-EVAL-046` | `IMG-PNL-02` | T1 | 模拟盘右上方标着 MODULE OUTPUT 的黑色大屏幕上，当前显示的功率读数和单位是多少？ | 右上方、MODULE OUTPUT、功率读数、单位 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-047` | `Q-EVAL-047` | `IMG-PNL-02` | T1 | 模拟盘中上部左侧第二列、标着 GT1 的机组转速数显表当前显示多少转每分钟？ | 左侧、第二列、GT1、转每分钟 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-048` | `Q-EVAL-048` | `IMG-PNL-02` | T2 (承接 Q-EVAL-046) | 在模拟盘右上方大号功率数显屏紧左侧那两个并排的圆形开关指示灯里，左边那一个亮的是红灯还是绿灯？ | 紧左侧、左边、红灯、绿灯（咬清左右） | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-049` | `Q-EVAL-049` | `IMG-PNL-03` | T1 | 这块蓝色切换台控制面板左下角印着的品牌名称是什么？ | 左下角、品牌名称 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-050` | `Q-EVAL-050` | `IMG-PNL-03` | T1 | 面板下半区两排透明帽按键中，最底下一排左起第三个亮绿灯的按键，它对应上方屏幕下层标着的功能名称是什么？ | 最底下一排、左起第三个、绿灯 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-051` | `Q-EVAL-051` | `IMG-PNL-03` | T2 (承接 Q-EVAL-050) | 面板左起第八列中，下面三行透明帽按键现在有没有点亮？ | 左起第八列、有没有点亮（咬清“有没有”） | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-052` | `Q-EVAL-052` | `IMG-PNL-04` | T1 | 面板左侧蓝色方框大圆形仪表盘上，当前指针指向刻度盘上的哪一个带符号数字？ | 左侧、仪表盘、指针、带符号数字 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-053` | `Q-EVAL-053` | `IMG-PNL-04` | T1 | 面板右侧标着 START-RUN 的黑色旋转开关，当前手柄指向 START 还是 RUN 档位？ | 右侧、START-RUN、START、RUN | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-054` | `Q-EVAL-054` | `IMG-PNL-04` | T2 (承接 Q-EVAL-052) | 左侧大圆形仪表正下方从左到右排列的三个金属按钮中，最右边那个按钮上方的通道编号是什么？ | 左侧、最右边、通道编号（咬清左右） | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-055` | `Q-EVAL-055` | `IMG-PNL-05` | T1 | 中右侧 GEN. 2 机柜的黑色控制器面板上，中上方标着 Breaker on 的指示灯现在有没有亮？ | 中右侧、GEN. 2、Breaker on、有没有亮 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-056` | `Q-EVAL-056` | `IMG-PNL-05` | T2 (承接 Q-EVAL-055) | 同一个 GEN. 2 控制器中央绿色液晶屏第二行显示的四位故障报警代码是多少？ | GEN. 2、绿色液晶屏、四位故障报警代码 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-057` | `Q-EVAL-057` | `IMG-PNL-05` | T3 (承接 Q-EVAL-056) | GEN. 2 控制器正下方最左侧标着 AUTO MAN DELOAD 的黑色旋钮，现在指向哪一档？ | 最左侧、AUTO、MAN、DELOAD | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-058` | `Q-EVAL-058` | `IMG-PNL-06` | T1 | 画面右侧红色机身上方印着的四位大号黑色机身编号是多少？ | 右侧、四位机身编号 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-059` | `Q-EVAL-059` | `IMG-PNL-06` | T1 | 深灰色控制台右侧斜面的 SANDVIK 金属铭牌上，标着的发动机功率 ENGINE POWER 是多少千瓦？ | 右侧、SANDVIK、发动机功率、千瓦 | `human_recorded` | `pending_record` | [ ] |
| `AUD-EVAL-060` | `Q-EVAL-060` | `IMG-PNL-06` | T2 (承接 Q-EVAL-059) | 中央内嵌黑色仪表盘最底下一排旋转开关中，最右边标着 S2 的大旋钮现在指向数字几？ | 最右边、S2、旋钮 | `human_recorded` | `pending_record` | [ ] |

---

## 六、覆盖量统计（真实进度：dev 已完成 5 条 verified，eval_test 仍为 0）

| 分组 | 题面已定 | 待录 (`pending_record`) | 已录待核 (`pending_review`) | 已复核 (`verified`) | 缺口 |
| :--- | ---: | ---: | ---: | ---: | ---: |
| 调试集真人录音 (`dev/human_recorded`) | 12（含 5 条优先试录） | 7 | 0 | 5 | 7 |
| 正式测试集真人录音 (`eval_test/human_recorded`) | 60 | 60 | 0 | 0 | 60 |
| 调试集合成语音 (`dev/tts_synthetic_non_eval`) | 0 | 0 | 0 | 0 | **严禁进正式统计** |
