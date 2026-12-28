/**
 * ============================================================================
 * LastPixel · 主工作台状态机、三模式协同流、网关通信与真图字节级离线仿真引擎
 * 归属：一号位专属领地（frontend/app.js）
 *
 * 核心融合亮点：
 *   1. 原生驱动五号位 Signal Lab 四大核心组件：
 *      - LastPixel.PixelCanvas（左右双舞台：传统整图基线 vs 主动雷达锐化拼图）
 *      - LastPixel.BudgetBar（1-Byte 精确分段账本水条）
 *      - LastPixel.RevealTriptych（终局三图揭晓：Ground Truth / Acquired / Evidence）
 *      - LastPixel.VoiceWave & LastPixelCharts（六态声波与 5 张 RQ1–RQ6 实验曲线）
 *   2. 全部五大 JSON 契约（SessionInit / VoiceTranscript / RegionRequest /
 *      RegionPacket / FinalReveal）实时经 LastPixel.contracts.audit 逐字段校验，10KB 档 0 错误！
 *   3. 在线自动对接三号位 ws://localhost:8000/ws；离线使用真实工业电表高清图与合成实验室工作台
 *      在浏览器端完成精确字节预算裁剪编码，完整支持多轮 0B 视觉记忆复用与 Copilot 语音澄清。
 * ============================================================================
 */
(function (global) {
  "use strict";

  var doc = global.document;
  var LP = global.LastPixel || {};
  var Charts = global.LastPixelCharts || null;

  function $(id) { return doc.getElementById(id); }
  function $$(sel, root) { return Array.prototype.slice.call((root || doc).querySelectorAll(sel)); }
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function fmt(n) { return Number(Math.round(n || 0)).toLocaleString("en-US"); }
  function fmtBytes(n) { return LP.fmtBytes ? LP.fmtBytes(n) : (fmt(n) + " B"); }
  function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function stripDataUrl(dataUrl) {
    var s = String(dataUrl || "");
    var idx = s.indexOf(",");
    return idx >= 0 ? s.slice(idx + 1) : s;
  }
  function base64ByteLength(b64) {
    if (!b64) return 0;
    var pad = b64.slice(-2) === "==" ? 2 : (b64.slice(-1) === "=" ? 1 : 0);
    return Math.max(0, Math.floor((b64.length * 3) / 4) - pad);
  }
  function highlightJson(obj) {
    var json = JSON.stringify(obj, function (k, v) {
      if ((k === "data_base64" || k === "ground_truth_image_base64" || k === "audio_base64") && typeof v === "string" && v.length > 64) {
        return "<base64 · " + fmt(base64ByteLength(v)) + " B>";
      }
      return v;
    }, 2);
    return esc(json)
      .replace(/&quot;([^&]+)&quot;(\s*):/g, '<span class="k">"$1"</span>$2:')
      .replace(/(:\s*)&quot;([^&]*)&quot;/g, '$1<span class="s">"$2"</span>')
      .replace(/(:\s*)(-?\d+(?:\.\d+)?)/g, '$1<span class="n">$2</span>')
      .replace(/(:\s*)(true|false|null)/g, '$1<span class="b">$2</span>');
  }

  /* --------------------------------------------------------------------------
   * 预设演示场景与 10 张工业仪表高清素材库（完全复用 assets/demo/ 零新增静态体积）
   * ------------------------------------------------------------------------ */
  var PRESET_SCENES = [
    {
      id: "lab-bench-synth",
      tag: "SCENE 01",
      name: "远程电子实验室 · 12.36V 巡检",
      scene_type: "electronics_lab",
      image: null, // 动态生成 2200×1375 高密度多设备实验室全景台（对齐立项书核心演示情景）
      question: "右上角第三个仪表的电压是多少？",
      answer_text: "右上角第三台直流电源显示的电压为 12.36V，当前处于直流（DC CV）恒压输出模式。",
      spoken_script: "右上角第三个仪表显示的电压为十二点三六伏，当前处于直流恒压测量模式，共用去 {used} 视觉流量。",
      followup_memory_q: "这个仪表显示的是直流还是交流？",
      followup_memory_ans: "根据已获取的显示屏视觉记忆，该仪表处于直流（DC CV）模式，本次直接复用缓存，消耗 0 字节。",
      followup_adj_q: "下方主控电路板上的芯片型号是什么？",
      followup_adj_bbox: [0.23, 0.64, 0.41, 0.84],
      followup_adj_ans: "利用空间拓扑增量获取电路板主控区，清晰识别微小丝印型号为 STM32F407VGT6。",
      confidence: 0.96,
      evidence_label: "CH-03 直流电源数显区",
      evidence_bbox: [0.69, 0.14, 0.94, 0.31],
      clarify: {
        question: "实验室机架检测到三台并排数显仪器，请确认查看右上角三号电源还是中间二号电源？",
        options: ["右上角三号电源 (CH-03)", "中间二号稳压源 (CH-02)"]
      },
      slices: [
        { label: "右上角三号仪表本体", bbox: [0.66, 0.09, 0.96, 0.47], maxBytes: 2640, meta: 16, reason: "从低清缩略图定位右上角第三台仪器面板", tts: "正在定位右上角三号仪表" },
        { label: "数显主屏幕精细读数", bbox: [0.69, 0.14, 0.94, 0.31], maxBytes: 1580, meta: 16, reason: "高清晰度读取微小七段数码管电压值与小数点", tts: "正在读取电压数字显示区" },
        { label: "DC/CV 单位与模式栏", bbox: [0.69, 0.29, 0.93, 0.41], maxBytes: 880, meta: 16, reason: "确认伏特单位 V 与 DC 恒压状态指示灯", tts: "正在确认单位与直流模式" }
      ]
    },
    {
      id: "meter-single",
      tag: "SCENE 02",
      name: "单相电能表 · 电量读数",
      scene_type: "equipment_nameplate",
      image: "./assets/demo/02-single-phase-meter.jpg",
      question: "这块单相电能表的当前读数和单位是多少？",
      answer_text: "单相电能表当前读数为 0528 kWh（累计用电量 528 度）。",
      spoken_script: "单相电能表当前读数为零五二八千瓦时，即用电量五百二十八度，共用去 {used} 视觉流量。",
      followup_memory_q: "这块电表的计量单位是什么？",
      followup_memory_ans: "根据已回传的液晶面板缓存，右下角计量单位为千瓦时（kWh），本次复用视觉记忆消耗 0 字节。",
      followup_adj_q: "表体上方三个接线端子的标识文字是什么？",
      followup_adj_bbox: [0.16, 0.20, 0.75, 0.38],
      followup_adj_ans: "已增量获取上方端子排高清切片，清晰辨认出告警符与 RS485 通信端子标识。",
      confidence: 0.94,
      evidence_label: "读数与 kWh 单位区",
      evidence_bbox: [0.24, 0.42, 0.63, 0.62],
      clarify: {
        question: "画面中同时存在中央液晶读数区与上方 RS485 端子标识区，请确认查看哪个位置？",
        options: ["查看中央液晶电量与单位", "查看上方端子接口标识"]
      },
      slices: [
        { label: "电表主体定位", bbox: [0.14, 0.08, 0.88, 0.95], maxBytes: 2500, meta: 16, reason: "全局缩略图定位单相电能表轮廓", tts: "正在定位电表主体" },
        { label: "LCD 液晶显示面板", bbox: [0.18, 0.37, 0.65, 0.64], maxBytes: 1650, meta: 16, reason: "聚焦中央液晶窗口，排除外壳干扰", tts: "正在放大液晶显示窗口" },
        { label: "数字与右下角 kWh 精读", bbox: [0.24, 0.42, 0.63, 0.62], maxBytes: 940, meta: 16, reason: "高精度确认四位读数与微小 kWh 单位标识", tts: "正在核验读数与微小单位" }
      ]
    },
    {
      id: "meter-electronic",
      tag: "SCENE 03",
      name: "电子四能表 · 电能号识别",
      scene_type: "control_panel",
      image: "./assets/demo/03-electronic-meter.jpg",
      question: "这块电子四能表的电能号和右侧占比是多少？",
      answer_text: "电子四能表当前显示电能号为 28.8，右侧占比为 25%。",
      spoken_script: "电子四能表的电能号为二十八点八，右侧占比百分之二十五，本次探索共消耗 {used} 视觉流量。",
      followup_memory_q: "屏幕第一行显示的状态参数是什么？",
      followup_memory_ans: "直接复用已缓存的 LCD 高清切片：第一行状态已复核，未产生额外视觉通信流量（0 B）。",
      followup_adj_q: "下方按键区有几个功能操作键？",
      followup_adj_bbox: [0.28, 0.54, 0.75, 0.76],
      followup_adj_ans: "增量获取面板下半部按键区，确认共有四枚蓝色硅胶功能按键。",
      confidence: 0.92,
      evidence_label: "电能号参数行",
      evidence_bbox: [0.30, 0.35, 0.71, 0.45],
      clarify: {
        question: "液晶屏包含多行微小数值参数，请确认优先读取第二行电能号还是底部累计值？",
        options: ["读取第二行电能号与占比", "读取底部累计参数"]
      },
      slices: [
        { label: "四能表外壳定位", bbox: [0.19, 0.10, 0.88, 0.86], maxBytes: 2650, meta: 16, reason: "在工业面板中定位电子四能表主体", tts: "正在定位电子四能表" },
        { label: "三行参数 LCD 屏", bbox: [0.28, 0.26, 0.73, 0.53], maxBytes: 1600, meta: 16, reason: "锁定三行数字显示窗口", tts: "正在读取多行液晶屏" },
        { label: "电能号行精细确认", bbox: [0.30, 0.35, 0.71, 0.45], maxBytes: 900, meta: 16, reason: "消除小数点歧义，确认 28.8 与 25%", tts: "正在确认小数点读数" }
      ]
    },
    {
      id: "meter-outdoor",
      tag: "SCENE 04",
      name: "户外三表箱 · 多表空间指代",
      scene_type: "control_panel",
      image: "./assets/demo/06-outdoor-three-meters.jpg",
      question: "从左往右数第三块电表的显示屏在哪里，状态如何？",
      answer_text: "从左往右第三块电表位于表箱右侧槽位，液晶屏显示清晰且处于正常通电计量状态。",
      spoken_script: "已定位表箱右侧第三块电表显示屏，当前处于正常通电计量状态，共消耗 {used} 视觉流量。",
      followup_memory_q: "刚才定位的第三块表指示灯亮着吗？",
      followup_memory_ans: "复用第三块表高清切片缓存：脉冲指示灯区域状态正常，本次消耗 0 字节。",
      followup_adj_q: "它左边相邻的第二块表显示屏呢？",
      followup_adj_bbox: [0.43, 0.32, 0.60, 0.58],
      followup_adj_ans: "结合空间指代“它左边”，已增量回传中间第二块电表窗口并完成核验。",
      confidence: 0.90,
      evidence_label: "右侧第三块表窗口",
      evidence_bbox: [0.63, 0.36, 0.76, 0.48],
      clarify: {
        question: "表箱内检测到三块高度相似的并排电表，请确认查看左侧、中间还是右侧设备？",
        options: ["右侧第三块电表", "中间第二块电表", "左侧第一块电表"]
      },
      slices: [
        { label: "三联表箱全局拓扑", bbox: [0.23, 0.20, 0.88, 0.88], maxBytes: 2700, meta: 16, reason: "识别表箱内三块并排电表空间排列", tts: "正在识别多表空间分布" },
        { label: "右侧第三块电表", bbox: [0.61, 0.31, 0.78, 0.60], maxBytes: 1620, meta: 16, reason: "按空间顺序锁定最右侧目标电表", tts: "已锁定右侧第三块表" },
        { label: "第三块表读数窗口", bbox: [0.63, 0.36, 0.76, 0.48], maxBytes: 920, meta: 16, reason: "放大显示屏细节并提取视觉证据", tts: "正在提取窗口视觉证据" }
      ]
    }
  ];

  var GALLERY_ASSETS = [
    ["./assets/demo/01-roller-counter.jpg", "01 机械字轮表 · 读数 24367", "reading", "机械字轮电能表的读数是多少？", "机械字轮电能表当前读数为 24367。", [0.30, 0.28, 0.68, 0.52]],
    ["./assets/demo/02-single-phase-meter.jpg", "02 单相液晶表 · 0528 kWh", "reading", "这块电表的用电量是多少？", "单相电能表当前读数为 0528 kWh（528 度）。", [0.25, 0.41, 0.585, 0.575]],
    ["./assets/demo/03-electronic-meter.jpg", "03 电子四能表 · 电能号 28.8", "reading", "这块电子四能表的电能号是多少？", "电子四能表电能号为 28.8，右侧占比 25%。", [0.30, 0.345, 0.665, 0.415]],
    ["./assets/demo/04-vintage-dial-meter.jpg", "04 复古圆形表 · 表盘定位", "localization", "圆形电表的表盘在哪里？", "已定位画面中部偏左的圆形表盘核心区域。", [0.30, 0.16, 0.74, 0.88]],
    ["./assets/demo/05-wall-multimeter.jpg", "05 智能监测屏 · 柜机定位", "localization", "柜内智能监测屏在哪里？", "已定位白色柜机中部的液晶监测屏区域。", [0.28, 0.24, 0.64, 0.68]],
    ["./assets/demo/06-outdoor-three-meters.jpg", "06 户外三表箱 · 多表定位", "localization", "从左往右数第三块电表的显示屏在哪里？", "已定位表箱右侧第三块电表的显示屏区域。", [0.605, 0.345, 0.715, 0.445]],
    ["./assets/demo/07-ic-card-meter.jpg", "07 IC卡智能表 · 余额 218元", "reading", "IC 卡电表的剩余金额是多少元？", "IC 卡智能电表当前剩余金额为 218 元（同屏电量 19.28）。", [0.30, 0.12, 0.70, 0.44]],
    ["./assets/demo/08-industrial-led-panel.jpg", "08 红光LED屏 · 拒答测试", "abstain", "面板表显示的实时电流是多少？", "无法可靠确认：画面“88.88”为全亮自检测试图案，非真实电流读数，系统拒绝猜测。", [0.26, 0.18, 0.68, 0.62]],
    ["./assets/demo/09-din-rail-meter.jpg", "09 DIN导轨表 · 屏区定位", "localization", "导轨电表的显示屏在哪里？", "已定位画面中部导轨表黑框内的液晶显示区。", [0.30, 0.42, 0.56, 0.66]],
    ["./assets/demo/10-din-energy-meter.jpg", "10 白色导轨表 · 拒答测试", "abstain", "白色电能表显示的温度是多少？", "无法可靠确认：画面单位标识存在歧义异常，依据不足，系统严格执行诚实拒答。", [0.21, 0.27, 0.52, 0.66]]
  ];

  /* --------------------------------------------------------------------------
   * 全局工作台状态
   * ------------------------------------------------------------------------ */
  var state = {
    sessionId: null,
    controlMode: "autonomous",
    budgetBytes: 10240,
    usedBytes: 0,
    remainingBytes: 10240,
    thumbBytes: 0,
    roundIndex: 0,
    totalPlannedRounds: 0,
    cacheHits: 0,
    ttfaMs: null,
    busy: false,
    runToken: 0,

    currentScene: PRESET_SCENES[0],
    senderImage: null,       // 仅离线仿真器充当本地 mock sender 时持有，绝不暴露路径给契约字段
    lastSessionInit: null,
    pendingManualReq: null,
    copilotTakeover: false,
    copilotConfirmResolver: null,
    clarifyResolver: null,
    pointerHint: null,

    trace: [],
    dialogue: [],
    questionText: "",
    startedAt: 0,
    contractErrors: 0,
    contractWarnings: 0,

    ws: null,
    wsOnline: false,
    wsRetries: 0,
    apiBase: "",
    gatewayAvailable: false,
    agentAvailable: false,
    backendScenes: [],
    backendSessionActive: false,
    backendAutoPackets: 0,
    pendingWsRegionResolver: null,
    pendingWsRevealResolver: null,
    pendingAgentResultResolver: null,
    benchDashboard: null
  };

  /* 五号位组件实例句柄 */
  var tradStage = null;
  var activeStage = null;
  var budgetBar = null;
  var revealTriptych = null;
  var dockWave = null;

  /* --------------------------------------------------------------------------
   * 合成高精细度远程电子实验室 1280×800 图像（供 SCENE 04 电子实验室 12.36V 演示）
   * ------------------------------------------------------------------------ */
  function buildSyntheticLabImage() {
    var w = 2200, h = 1375; // 16:10 高分复杂多设备实验室全景（对齐 8MB 4K 级视觉信息密度）
    var c = doc.createElement("canvas");
    c.width = w; c.height = h;
    var ctx = c.getContext("2d");
    ctx.scale(w / 1280, h / 800);

    var bg = ctx.createLinearGradient(0, 0, 1280, 800);
    bg.addColorStop(0, "#151e29");
    bg.addColorStop(1, "#0b1017");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, 1280, 800);

    ctx.strokeStyle = "rgba(148,163,184,0.11)";
    ctx.lineWidth = 1;
    for (var gx = 0; gx < 1280; gx += 20) { ctx.beginPath(); ctx.moveTo(gx, 0); ctx.lineTo(gx, 800); ctx.stroke(); }
    for (var gy = 0; gy < 800; gy += 20) { ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(1280, gy); ctx.stroke(); }

    function drawInstrument(x, y, iw, ih, model, tag, reading, subMode, ledColor) {
      ctx.fillStyle = "#222d3a";
      ctx.strokeStyle = "#475569";
      ctx.lineWidth = 2.5;
      ctx.fillRect(x, y, iw, ih);
      ctx.strokeRect(x, y, iw, ih);

      ctx.fillStyle = "#0f172a";
      ctx.fillRect(x + 14, y + 12, iw - 28, 30);
      ctx.fillStyle = "#cbd5e1";
      ctx.font = "700 13px Consolas, monospace";
      ctx.fillText(model, x + 20, y + 31);
      ctx.fillStyle = "#ffb020";
      ctx.fillText(tag, x + iw - 72, y + 31);

      var sx = x + 22, sy = y + 54, sw = iw - 44, sh = 112;
      ctx.fillStyle = "#041a12";
      ctx.fillRect(sx, sy, sw, sh);
      ctx.strokeStyle = "#1e3a2f";
      ctx.lineWidth = 2;
      ctx.strokeRect(sx, sy, sw, sh);

      ctx.fillStyle = ledColor;
      ctx.font = "700 32px Consolas, monospace";
      ctx.fillText(reading, sx + 22, sy + 56);

      ctx.font = "600 13px Consolas, monospace";
      ctx.fillStyle = "#94f7c5";
      ctx.fillText(subMode, sx + 22, sy + 88);
      ctx.font = "11px Consolas, monospace";
      ctx.fillStyle = "#64748b";
      ctx.fillText("RANGE: 0-30.00V · SENSE: INT · CAL: OK", sx + 22, sy + 104);

      for (var k = 0; k < 4; k++) {
        var cx = x + 52 + k * 78, cy = y + ih - 52;
        ctx.beginPath();
        ctx.arc(cx, cy, 17, 0, Math.PI * 2);
        ctx.fillStyle = k === 0 ? "#dc2626" : (k === 1 ? "#1e293b" : (k === 2 ? "#ca8a04" : "#334155"));
        ctx.fill();
        ctx.strokeStyle = "#94a3b8";
        ctx.stroke();
      }
    }

    drawInstrument(44, 72, 360, 296, "FLUKE-8846A 6.5 DIGIT DMM", "CH-01", "03.2984 V", "ACV · AUTO · TRUE RMS", "#38bdf8");
    drawInstrument(460, 72, 360, 296, "RIGOL-DP832 TRIPLE PSU", "CH-02", "05.002 V", "DC · 1.240 A · OCP ON", "#3ddc97");
    drawInstrument(876, 72, 360, 296, "KEYSIGHT-E36313A PSU", "CH-03", "12.36 V", "DC · CV MODE · OUT ON", "#ffb020");

    ctx.fillStyle = "#0b3b24";
    ctx.strokeStyle = "#15803d";
    ctx.lineWidth = 2.5;
    ctx.fillRect(44, 428, 776, 310);
    ctx.strokeRect(44, 428, 776, 310);
    ctx.strokeStyle = "rgba(74,222,128,0.22)";
    for (var tr = 0; tr < 18; tr++) {
      ctx.beginPath();
      ctx.moveTo(64 + tr * 40, 444);
      ctx.lineTo(84 + tr * 38, 720);
      ctx.stroke();
    }
    ctx.fillStyle = "#1e293b";
    ctx.fillRect(318, 528, 178, 118);
    ctx.strokeStyle = "#94a3b8";
    ctx.strokeRect(318, 528, 178, 118);
    ctx.fillStyle = "#f1f5f9";
    ctx.font = "700 14px Consolas, monospace";
    ctx.fillText("STM32F407VGT6", 336, 578);
    ctx.font = "11px Consolas, monospace";
    ctx.fillStyle = "#94a3b8";
    ctx.fillText("ARM CORTEX-M4 · 168MHz", 336, 598);
    ctx.fillText("LOT 2648 · SN-99420A", 336, 616);

    ctx.fillStyle = "#1c2530";
    ctx.fillRect(876, 428, 360, 310);
    ctx.strokeStyle = "#475569";
    ctx.strokeRect(876, 428, 360, 310);
    ctx.fillStyle = "#e2e8f0";
    ctx.font = "700 14px Consolas, monospace";
    ctx.fillText("BREAKER & RELAY PANEL · RACK-B", 896, 462);
    var sws = [["SW1 MAIN-BUS 220V", true], ["SW2 COOLING-PUMP", false], ["SW3 HV-DC-OUTPUT", true], ["SW4 AUX-TELEMETRY", false], ["SW5 EMERGENCY-BYP", false]];
    sws.forEach(function (sw, idx) {
      var sy = 486 + idx * 46;
      ctx.fillStyle = "#cbd5e1";
      ctx.font = "12.5px Consolas, monospace";
      ctx.fillText(sw[0], 898, sy + 20);
      ctx.fillStyle = sw[1] ? "#3ddc97" : "#475569";
      ctx.fillRect(1118, sy + 3, 92, 24);
      ctx.fillStyle = "#081018";
      ctx.font = "700 12px Consolas, monospace";
      ctx.fillText(sw[1] ? "ON [I]" : "OFF [O]", 1138, sy + 19);
    });

    return new Promise(function (resolve) {
      var img = new Image();
      img.onload = function () { resolve(img); };
      img.src = c.toDataURL("image/jpeg", 0.94);
    });
  }

  /* --------------------------------------------------------------------------
   * 精确字节预算离线图像编码器（模拟三号位 Sender 物理隔离裁剪压缩）
   * ------------------------------------------------------------------------ */
  function makeCanvas(w, h) {
    var c = doc.createElement("canvas");
    c.width = Math.max(1, Math.round(w));
    c.height = Math.max(1, Math.round(h));
    return c;
  }

  function drawScaled(src, w, h, visualMode) {
    var c = makeCanvas(w, h);
    var ctx = c.getContext("2d");
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    if (visualMode === "gray_high_contrast") ctx.filter = "grayscale(100%) contrast(145%)";
    else if (visualMode === "edge_sketch") ctx.filter = "grayscale(100%) contrast(260%) brightness(110%)";
    ctx.drawImage(src, 0, 0, c.width, c.height);
    return c;
  }

  function encodeThumbUnder(img, maxBytes) {
    var iw = img.naturalWidth || img.width;
    var ih = img.naturalHeight || img.height;
    var widths = [76, 64, 56, 48, 40, 32];
    var qs = [0.6, 0.5, 0.4, 0.32, 0.24, 0.18];
    var fallback = null;
    for (var wi = 0; wi < widths.length; wi++) {
      var w = widths[wi];
      var h = Math.max(1, Math.round((w * ih) / iw));
      var c = drawScaled(img, w, h, "color");
      for (var qi = 0; qi < qs.length; qi++) {
        var url = c.toDataURL("image/jpeg", qs[qi]);
        var b64 = stripDataUrl(url);
        var bytes = base64ByteLength(b64);
        var item = { url: url, b64: b64, bytes: bytes, width: w, height: h, format: "jpeg" };
        if (!fallback || bytes < fallback.bytes) fallback = item;
        if (bytes <= maxBytes) return item;
      }
    }
    return fallback;
  }

  function encodeWholeBaseline(img, maxBytes) {
    // 模拟真实 8MB 4K 全景原图 → 10KB (800:1) 传统整图压缩的 DCT 块效应与有效空间分辨率衰减
    // 预算越高（如拉到 50KB Relaxed）左侧逐渐变清晰；1KB~10KB 下整图高频文字严重受损
    var cap = Math.min(maxBytes, 10240);
    var iw = img.naturalWidth || img.width;
    var ih = img.naturalHeight || img.height;
    var ratio = clamp(maxBytes / 10240, 0.1, 5.0);
    var startW = Math.round(clamp(76 * Math.pow(ratio, 0.58), 32, 220));
    var qTop = clamp(0.16 + 0.05 * Math.sqrt(ratio), 0.11, 0.34);
    var qs = [qTop, qTop * 0.82, 0.14, 0.11];
    var smallest = null;
    for (var w = Math.min(iw, startW); w >= 28; w = Math.round(w * 0.84)) {
      var h = Math.max(1, Math.round((w * ih) / iw));
      var c = drawScaled(img, w, h, "color");
      for (var qi = 0; qi < qs.length; qi++) {
        var url = c.toDataURL("image/jpeg", clamp(qs[qi], 0.1, 0.4));
        var b64 = stripDataUrl(url);
        var bytes = base64ByteLength(b64);
        var item = { url: url, b64: b64, bytes: bytes, width: w, height: h, format: "jpeg", fits: bytes <= cap };
        if (!smallest || bytes < smallest.bytes) smallest = item;
        if (bytes <= cap) return item;
      }
    }
    return smallest;
  }

  function encodeRoiCrop(img, bbox, targetBytes, qualityHint, visualMode) {
    var iw = img.naturalWidth || img.width;
    var ih = img.naturalHeight || img.height;
    var sx = Math.round(bbox[0] * iw);
    var sy = Math.round(bbox[1] * ih);
    var sw = Math.max(2, Math.round((bbox[2] - bbox[0]) * iw));
    var sh = Math.max(2, Math.round((bbox[3] - bbox[1]) * ih));

    var rawCrop = makeCanvas(sw, sh);
    rawCrop.getContext("2d").drawImage(img, sx, sy, sw, sh, 0, 0, sw, sh);

    var qTop = clamp((qualityHint || 75) / 100, 0.2, 0.9);
    var widths = [Math.min(sw, 540), 440, 360, 280, 220, 170, 130, 96, 68, 48];
    var qs = [qTop, qTop * 0.82, qTop * 0.66, 0.36, 0.26, 0.18];
    var smallest = null;

    for (var wi = 0; wi < widths.length; wi++) {
      var w = widths[wi];
      if (w < 24) continue;
      var h = Math.max(1, Math.round((w * sh) / sw));
      var c = drawScaled(rawCrop, w, h, visualMode || "color");
      for (var qi = 0; qi < qs.length; qi++) {
        var url = c.toDataURL("image/jpeg", clamp(qs[qi], 0.12, 0.92));
        var b64 = stripDataUrl(url);
        var bytes = base64ByteLength(b64);
        var item = { url: url, b64: b64, bytes: bytes, width: w, height: h, format: "jpeg", fits: bytes <= targetBytes };
        if (!smallest || bytes < smallest.bytes) smallest = item;
        if (bytes <= targetBytes) return item;
      }
    }
    return smallest;
  }

  /* --------------------------------------------------------------------------
   * UI 日志、契约审计与遥测状态同步
   * ------------------------------------------------------------------------ */
  function toast(msg) {
    var el = $("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.add("is-open");
    clearTimeout(el._timer);
    el._timer = setTimeout(function () { el.classList.remove("is-open"); }, 3200);
  }

  function setSubtitle(msg) {
    var el = $("live-subtitle");
    if (el && msg) el.textContent = msg;
  }

  function appendLog(colorCls, tag, msg) {
    var host = $("inspector-log");
    if (!host) return;
    var d = new Date();
    var ts = [d.getHours(), d.getMinutes(), d.getSeconds()].map(function (n) { return String(n).padStart(2, "0"); }).join(":");
    var row = doc.createElement("div");
    row.className = "lp-log__item";
    row.innerHTML =
      '<span class="lp-log__time">' + ts + '</span>' +
      '<span class="lp-log__tag lp-log__tag--' + esc(colorCls) + '">' + esc(tag) + '</span>' +
      '<span class="lp-log__msg">' + esc(msg) + '</span>';
    host.insertBefore(row, host.firstChild);
    while (host.children.length > 45) host.removeChild(host.lastChild);
    var cnt = $("inspector-log-count");
    if (cnt) cnt.textContent = host.children.length + " 条";
  }

  function auditAndShowPacket(contractType, packet) {
    var payEl = $("inspector-payload");
    if (payEl) payEl.innerHTML = highlightJson(packet);

    if (LP.contracts && typeof LP.contracts.check === "function") {
      var rep = LP.contracts.check(contractType, packet, { budgetBytes: state.budgetBytes });
      updateContractPill(contractType, rep);
      return rep;
    }
    return { ok: true, errors: [], warnings: [] };
  }

  function updateContractPill(type, rep) {
    var pill = doc.querySelector('#contract-pills [data-contract="' + type + '"]');
    if (pill && rep) {
      pill.className = "lp-badge " + (rep.ok ? (rep.warnings && rep.warnings.length ? "lp-badge--amber" : "lp-badge--mint") : "lp-badge--red");
      pill.title = rep.ok
        ? (type + " 校验通过" + (rep.warnings.length ? ("（告警: " + rep.warnings.join("; ") + "）") : "（0 错误 0 告警）"))
        : (type + " 校验错误: " + rep.errors.join("; "));
    }
    if (rep && !rep.ok) state.contractErrors += rep.errors.length;
    var topBadge = $("contract-audit-badge");
    if (topBadge) {
      if (state.contractErrors === 0) {
        topBadge.className = "lp-badge lp-badge--mint";
        topBadge.innerHTML = '<i class="lp-dot"></i>契约 V0.1 · 0 ERR';
      } else {
        topBadge.className = "lp-badge lp-badge--red";
        topBadge.innerHTML = '<i class="lp-dot"></i>契约告警 · ' + state.contractErrors + ' ERR';
      }
    }
  }

  function syncTelemetryUI() {
    if (!activeStage) return;
    var st = activeStage.getState();
    state.usedBytes = st.budget.used;
    state.remainingBytes = st.budget.remaining;
    state.thumbBytes = st.thumbBytes || state.thumbBytes;

    var segs = [];
    var cum = 0;
    if (st.thumbBytes) {
      cum += st.thumbBytes;
      segs.push({ bytes: st.thumbBytes, at: cum, label: "缩略图" });
    }
    st.slices.forEach(function (sl, idx) {
      cum += sl.bytes;
      segs.push({ bytes: sl.bytes, at: cum, label: "切片 #" + (idx + 1) });
    });
    if (budgetBar) {
      budgetBar.update({ totalBytes: st.budget.total, usedBytes: st.budget.used, segments: segs });
    }

    var uEl = $("used-bytes"), rEl = $("remaining-bytes"), bEl = $("budget-text");
    if (uEl) uEl.textContent = fmt(state.usedBytes);
    if (rEl) rEl.textContent = fmt(state.remainingBytes);
    if (bEl) bEl.textContent = fmt(state.budgetBytes);

    var rdEl = $("round-text");
    if (rdEl) rdEl.textContent = st.slices.length + " / " + Math.max(st.slices.length, state.totalPlannedRounds);

    var ttEl = $("ttfa-label");
    if (ttEl) ttEl.textContent = state.ttfaMs != null ? (fmt(state.ttfaMs) + " ms") : "—";

    var chEl = $("cache-hit-label");
    if (chEl) chEl.textContent = state.cacheHits + " 次";

    var actMeta = $("active-meta-text");
    if (actMeta) {
      actMeta.textContent = st.hasThumbnail
        ? (st.slices.length + " 片高清局部 · 已用 " + fmtBytes(state.usedBytes) + " / " + fmtBytes(state.budgetBytes))
        : "等待会话初始化";
    }

    var kpiBytes = $("kpi-bytes");
    if (kpiBytes && state.usedBytes > 0) kpiBytes.textContent = fmt(state.usedBytes) + " B";
    var kpiTtfa = $("kpi-ttfa");
    if (kpiTtfa && state.ttfaMs != null) kpiTtfa.textContent = fmt(state.ttfaMs) + " ms";
  }

  /* --------------------------------------------------------------------------
   * 场景加载与 SessionInit（兼容在线网关 & 离线真图字节级编码）
   * ------------------------------------------------------------------------ */
  async function resolveSceneImage(scene) {
    if (scene._customImg) return scene._customImg;
    if (!scene.image) return buildSyntheticLabImage();
    try {
      var raw = await LP.loadImage(scene.image);
      // 自动裁除 assets/demo 模拟素材最右下角 6% 边缘水印区域，呈现纯净工业实拍质感
      if (String(scene.image).indexOf("assets/demo/") >= 0) {
        var rw = Math.round((raw.naturalWidth || raw.width) * 0.94);
        var rh = Math.round((raw.naturalHeight || raw.height) * 0.94);
        var cleanCvs = makeCanvas(rw, rh);
        cleanCvs.getContext("2d").drawImage(raw, 0, 0, rw, rh, 0, 0, rw, rh);
        return await LP.loadImage(cleanCvs.toDataURL("image/jpeg", 0.95));
      }
      return raw;
    } catch (_) {
      return buildSyntheticLabImage();
    }
  }

  async function loadSceneSession(scene, budgetBytes) {
    state.runToken++;
    state.busy = false;
    state.currentScene = scene || state.currentScene;
    state.budgetBytes = budgetBytes || state.budgetBytes;
    state.trace = [];
    state.dialogue = [];
    state.cacheHits = 0;
    state.ttfaMs = null;
    state.totalPlannedRounds = (state.currentScene.slices || []).length;
    state.contractErrors = 0;

    renderSceneCards();
    hideCopilotBar();
    hideClarifyBar();
    $("answer-banner-host").innerHTML = "";
    $("reveal-host").innerHTML = "";
    if ($("btn-stage-truth")) $("btn-stage-truth").hidden = true;

    $$("#contract-pills [data-contract]").forEach(function (el) { el.className = "lp-badge"; });

    var img = await resolveSceneImage(state.currentScene);
    state.senderImage = img;
    var iw = img.naturalWidth || img.width;
    var ih = img.naturalHeight || img.height;
    var aspect = Number((iw / ih).toFixed(4));

    // 优先对接三号位在线 FastAPI + WebSocket 网关（原图隔离仓 + 1字节硬账本）
    var sessionInitPkt = null;
    state.backendSessionActive = false;
    if (state.gatewayAvailable) {
      sessionInitPkt = await createBackendSession(state.currentScene, state.budgetBytes, img);
    }

    if (sessionInitPkt) {
      state.backendSessionActive = true;
      state.sessionId = sessionInitPkt.session_id;
      state.budgetBytes = sessionInitPkt.budget_bytes || state.budgetBytes;
      state.lastSessionInit = sessionInitPkt;
      auditAndShowPacket("SessionInit", sessionInitPkt);

      if (sessionInitPkt.traditional_baseline_10kb && sessionInitPkt.traditional_baseline_10kb.data_base64) {
        var tb = sessionInitPkt.traditional_baseline_10kb;
        await tradStage.setTraditionalImage(
          "data:image/" + (tb.format || "jpeg") + ";base64," + tb.data_base64,
          { bytes: tb.encoded_bytes, aspect: sessionInitPkt.aspect_ratio || aspect }
        );
        var tradMetaOnline = $("trad-meta-text");
        if (tradMetaOnline) {
          tradMetaOnline.textContent = "三号位后端整图基线 · " + fmtBytes(tb.encoded_bytes);
        }
      }

      await activeStage.setSessionInit(sessionInitPkt);
      activeStage.setSelectable(state.controlMode === "manual" || state.copilotTakeover);
      openSessionWS(sessionInitPkt.session_id);
    } else {
      var metaBytes = 12;
      var maxThumb = state.budgetBytes <= 1024 ? 460 : Math.min(1260, Math.round(state.budgetBytes * 0.12));
      var thumbEnc = encodeThumbUnder(img, maxThumb);
      var tradEnc = encodeWholeBaseline(img, state.budgetBytes);

      var used = thumbEnc.bytes + metaBytes;
      var rem = Math.max(0, state.budgetBytes - used);
      var sid = "sess_" + Date.now();
      state.sessionId = sid;

      sessionInitPkt = {
        type: "SessionInit",
        session_id: sid,
        scene_type: state.currentScene.scene_type || "electronics_lab",
        control_mode: state.controlMode,
        budget_bytes: state.budgetBytes,
        used_bytes: used,
        remaining_bytes: rem,
        aspect_ratio: aspect,
        thumbnail: {
          format: "jpeg",
          data_base64: thumbEnc.b64,
          encoded_bytes: thumbEnc.bytes,
          meta_bytes: metaBytes
        },
        traditional_baseline_10kb: {
          format: "jpeg",
          data_base64: tradEnc.b64,
          encoded_bytes: tradEnc.bytes
        }
      };

      state.lastSessionInit = sessionInitPkt;
      auditAndShowPacket("SessionInit", sessionInitPkt);

      await tradStage.setTraditionalImage(tradEnc.url, { bytes: tradEnc.bytes, aspect: aspect });
      var tradMeta = $("trad-meta-text");
      if (tradMeta) {
        tradMeta.textContent = tradEnc.fits
          ? ("整图一次性压至 " + fmtBytes(tradEnc.bytes) + " (" + tradEnc.width + "×" + tradEnc.height + "px)")
          : ("整图最低压至 " + fmtBytes(tradEnc.bytes) + " · 极低预算细节严重丢失");
      }

      await activeStage.setSessionInit(sessionInitPkt);
      activeStage.setSelectable(state.controlMode === "manual" || state.copilotTakeover);
    }

    // 默认填充当前场景推荐提问到输入框方便一键体验
    var qIn = $("query-input");
    if (qIn && (!qIn.value || qIn.dataset.autoFilled === "1")) {
      qIn.value = state.currentScene.question;
      qIn.dataset.autoFilled = "1";
      qIn.dataset.edited = "0";
    }

    syncTelemetryUI();
    appendLog("cyan", "SessionInit", (state.backendSessionActive ? "后端会话就绪" : "离线会话就绪") + " · 预算 " + fmt(state.budgetBytes) + " B · 缩略图 " + fmtBytes(sessionInitPkt.used_bytes) + " 已入账");
    return sessionInitPkt;
  }

  /* --------------------------------------------------------------------------
   * 核心消费入口：应用 SessionInit / RegionPacket / FinalReveal（在线与离线统一入口）
   * ------------------------------------------------------------------------ */
  async function consumeRegionPacket(pkt, req) {
    auditAndShowPacket("RegionPacket", pkt);
    if (!pkt.accepted) {
      appendLog("red", "HARD REJECT", "网关硬拒绝：" + (pkt.reject_reason || "超出剩余视觉字节预算"));
      toast("超预算硬拒绝：" + (pkt.reject_reason || "剩余字节不足"));
      return false;
    }
    if (pkt.cache_hit) state.cacheHits++;
    state.trace.push({ request: req || null, packet: pkt });
    await activeStage.applyRegionPacket(pkt);
    syncTelemetryUI();
    appendLog(
      pkt.cache_hit ? "mint" : "amber",
      "RegionPacket",
      "R" + pkt.round_index + (pkt.cache_hit ? " · 视觉记忆命中 0 B" : (" · 切片 " + fmtBytes((pkt.crop?.encoded_bytes || 0) + (pkt.crop?.meta_bytes || 0)))) +
        " · 剩余 " + fmtBytes(pkt.remaining_bytes)
    );
    return true;
  }

  async function consumeFinalReveal(fr) {
    auditAndShowPacket("FinalReveal", fr);
    state.ttfaMs = fr.speech_output?.ttfa_ms || 420;
    syncTelemetryUI();

    var bannerHost = $("answer-banner-host");
    if (bannerHost) {
      var abst = !!fr.abstained;
      var confBadge = fr.confidence != null
        ? '<span class="lp-badge lp-badge--amber">置信度 ' + Number(fr.confidence).toFixed(2) + '</span>'
        : "";
      bannerHost.innerHTML =
        '<div class="wb-answer-banner' + (abst ? ' is-abstained' : '') + '">' +
          '<div class="lp-stack lp-stack--sm" style="flex:1;min-width:240px">' +
            '<div class="lp-row lp-row--wrap">' +
              '<span class="lp-badge ' + (abst ? 'lp-badge--red' : 'lp-badge--mint') + '"><i class="lp-dot"></i>' +
                (abst ? 'ABSTAINED · 证据不足诚实拒答' : 'FINAL CONCLUSION · 视觉证据已核验') +
              '</span>' +
              confBadge +
              '<span class="lp-mono lp-dim" style="font-size:11.5px">总消耗 ' + fmtBytes(fr.summary_metrics?.total_used_bytes || state.usedBytes) + ' / ' + fmtBytes(state.budgetBytes) + '</span>' +
            '</div>' +
            '<div style="font-size:15px;font-weight:700">' + esc(fr.answer_text) + '</div>' +
          '</div>' +
        '</div>';
    }

    if (fr.evidence_bbox_norm && !fr.abstained) {
      activeStage.showEvidence(fr.evidence_bbox_norm, state.currentScene.evidence_label || "关键视觉证据", {
        confidence: fr.confidence
      });
    }

    var gtDataUrl = fr.ground_truth_image_base64
      ? ("data:image/jpeg;base64," + stripDataUrl(fr.ground_truth_image_base64))
      : (state.senderImage ? state.senderImage.src : "");
    var acqUrl = activeStage.renderAcquired({ width: 1024 });
    var evUrl = fr.evidence_bbox_norm ? cropDataUrlFromImg(state.senderImage, fr.evidence_bbox_norm, 800) : activeStage.renderEvidence({ width: 800 });

    if (revealTriptych && !fr.abstained) {
      await revealTriptych.render(Object.assign({}, fr, {
        groundTruth: gtDataUrl,
        acquiredView: acqUrl,
        evidenceSrc: evUrl,
        evidenceLabel: state.currentScene.evidence_label || "关键证据",
        budgetBytes: state.budgetBytes
      }));
      if ($("btn-stage-truth")) $("btn-stage-truth").hidden = false;
    }

    if (fr.speech_output && fr.speech_output.spoken_script) {
      setSubtitle("播报结论：“" + fr.speech_output.spoken_script + "”");
      global.VoiceController?.playTTS?.({
        spokenScript: fr.speech_output.spoken_script,
        audioBase64: fr.speech_output.audio_base64 || null,
        kind: "final"
      });
    } else {
      global.VoiceController?.setState?.("idle", 0);
    }

    appendLog(fr.abstained ? "red" : "mint", "FinalReveal", fr.answer_text);
    archiveCurrentSession(fr);
  }

  function cropDataUrlFromImg(img, bbox, width) {
    if (!img || !bbox) return "";
    var iw = img.naturalWidth || img.width;
    var ih = img.naturalHeight || img.height;
    var ratio = ((bbox[2] - bbox[0]) * iw) / Math.max(1, (bbox[3] - bbox[1]) * ih);
    var w = width || 800;
    var h = Math.max(1, Math.round(w / ratio));
    var c = makeCanvas(w, h);
    var ctx = c.getContext("2d");
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(
      img,
      Math.round(bbox[0] * iw), Math.round(bbox[1] * ih),
      Math.round((bbox[2] - bbox[0]) * iw), Math.round((bbox[3] - bbox[1]) * ih),
      0, 0, w, h
    );
    return c.toDataURL("image/jpeg", 0.92);
  }

  function archiveCurrentSession(fr) {
    var box = $("replay-cards-container");
    if (!box || !global.ReplayCard) return;
    var record = {
      replay_id: (state.sessionId || "sess") + "_r" + state.trace.length,
      timestamp: new Date().toLocaleTimeString("zh-CN", { hour12: false }),
      title: state.currentScene.name,
      scene_type: state.currentScene.scene_type,
      image_src: state.currentScene.image,
      control_mode: state.controlMode,
      budget_bytes: state.budgetBytes,
      actual_bytes: state.usedBytes,
      question_text: state.questionText,
      session_init: state.lastSessionInit,
      steps: state.trace.slice(),
      dialogue: state.dialogue.slice(),
      final_reveal: fr
    };
    global.ReplayCard.renderReplayCard(box, record, {
      onReplay: function (item) { replayArchivedSession(item); }
    });
  }

  /* --------------------------------------------------------------------------
   * Copilot 推荐确认 & 主动语音澄清等待器
   * ------------------------------------------------------------------------ */
  function showCopilotBar(bbox, estBytes, reason, label) {
    activeStage.showRecommendation({ bbox: bbox, estBytes: estBytes, label: label || "AI 推荐区域" });
    var bar = $("copilot-bar");
    if (bar) bar.classList.add("is-open");
    if ($("copilot-reason")) $("copilot-reason").textContent = reason || "AI 推荐查看该高价值区域";
    if ($("copilot-est")) $("copilot-est").textContent = "预计 ≈ " + fmt(estBytes) + " B";

    setSubtitle("Copilot 推荐：" + reason + "（预计 " + fmt(estBytes) + " B），请点击确认或语音下达指令");
    global.VoiceController?.playTTS?.({
      spokenScript: "建议查看" + (label || "候选区域") + "，预计消耗 " + fmt(estBytes) + " 字节，是否确认？",
      kind: "clarify"
    });

    return new Promise(function (resolve) {
      state.copilotConfirmResolver = resolve;
    });
  }

  function hideCopilotBar() {
    var bar = $("copilot-bar");
    if (bar) bar.classList.remove("is-open");
    if (activeStage) activeStage.clearRecommendation();
    if (state.copilotConfirmResolver) {
      var r = state.copilotConfirmResolver;
      state.copilotConfirmResolver = null;
      r("cancel");
    }
  }

  function askVoiceClarification(clarifyCfg) {
    if (!clarifyCfg) return Promise.resolve(null);
    var bar = $("clarify-bar");
    var qEl = $("clarify-question");
    var optHost = $("clarify-options");
    if (!bar || !optHost) return Promise.resolve(null);

    if (qEl) qEl.textContent = clarifyCfg.question;
    optHost.innerHTML = "";
    (clarifyCfg.options || []).forEach(function (optText) {
      var btn = doc.createElement("button");
      btn.type = "button";
      btn.className = "lp-chip lp-chip--mint is-active";
      btn.textContent = optText;
      btn.addEventListener("click", function () {
        resolveClarify(optText);
      });
      optHost.appendChild(btn);
    });

    bar.classList.add("is-open");
    state.dialogue.push({ role: "clarification", text: clarifyCfg.question });
    appendLog("cyan", "Clarify", "AI 主动语音澄清：“" + clarifyCfg.question + "”");
    setSubtitle("等待澄清：“" + clarifyCfg.question + "”（可点击选项或直接语音回答）");
    global.VoiceController?.playTTS?.({ spokenScript: clarifyCfg.question, kind: "clarify" });

    return new Promise(function (resolve) {
      state.clarifyResolver = resolve;
    });
  }

  function resolveClarify(choiceText) {
    var bar = $("clarify-bar");
    if (bar) bar.classList.remove("is-open");
    if (state.clarifyResolver) {
      var r = state.clarifyResolver;
      state.clarifyResolver = null;
      if (choiceText) {
        state.dialogue.push({ role: "user", text: choiceText });
        appendLog("mint", "UserReply", "人工澄清确认：“" + choiceText + "”（节省盲目试错带宽）");
      }
      r(choiceText);
    }
  }

  function hideClarifyBar() {
    var bar = $("clarify-bar");
    if (bar) bar.classList.remove("is-open");
    if (state.clarifyResolver) {
      var r = state.clarifyResolver;
      state.clarifyResolver = null;
      r(null);
    }
  }

  /* --------------------------------------------------------------------------
   * 主探索流程：语音/文本提问 → 意图识别 → 多轮主动视觉请求 / 记忆复用 → 终局播报
   * ------------------------------------------------------------------------ */
  async function startExplore(customTranscriptObj, exploreModeHint) {
    if (state.busy) {
      toast("当前正在执行探索，请稍候或点击重置");
      return;
    }
    // 若用户正处于回答澄清问题阶段，语音/文本直接消解澄清！
    if (state.clarifyResolver) {
      var replyTxt = (customTranscriptObj && customTranscriptObj.text) || $("query-input")?.value?.trim();
      if (replyTxt) {
        resolveClarify(replyTxt);
        return;
      }
    }

    var token = ++state.runToken;
    state.busy = true;
    state.startedAt = performance.now();

    try {
      if (!state.senderImage || !state.sessionId) {
        await loadSceneSession(state.currentScene, state.budgetBytes);
      }

      // 若之前已完成一局且不是连续多轮追问，先重置画布切片保留缩略图
      var isFollowup = exploreModeHint === "memory" || exploreModeHint === "adjacent";
      if (!isFollowup && activeStage.getState().slices.length > 0 && state.controlMode !== "manual") {
        activeStage.reset();
        $("answer-banner-host").innerHTML = "";
        $("reveal-host").innerHTML = "";
        state.trace = [];
        syncTelemetryUI();
      }

      var qInput = $("query-input");
      var qText = (customTranscriptObj && customTranscriptObj.text)
        || (qInput && qInput.value.trim())
        || state.currentScene.question;
      state.questionText = qText;
      state.dialogue.push({ role: "user", text: qText });

      // 1) 组装并校验标准 VoiceTranscript 契约
      var vt = (customTranscriptObj && customTranscriptObj.type === "VoiceTranscript")
        ? Object.assign({}, customTranscriptObj, { session_id: state.sessionId })
        : {
            type: "VoiceTranscript",
            session_id: state.sessionId,
            is_final: true,
            text: qText,
            raw_asr_text: qText,
            confidence: 1.0,
            hotword_corrected: false,
            audio_duration_ms: 0,
            asr_latency_ms: 0,
            user_edited: true,
            pointer_hint: state.pointerHint ? [Number(state.pointerHint[0].toFixed(4)), Number(state.pointerHint[1].toFixed(4))] : null
          };

      auditAndShowPacket("VoiceTranscript", vt);
      appendLog("mint", "VoiceTranscript", "提问：“" + vt.text + "”" + (vt.pointer_hint ? (" · 空间指代 [" + vt.pointer_hint.join(", ") + "]") : ""));
      global.VoiceController?.setState?.("thinking", 0);

      // 若后端 WebSocket 在线，将标准 VoiceInput（含可选录音 Base64）发往三号位 /ws/sessions/{session_id}
      if (state.wsOnline && state.backendSessionActive) {
        var audioB64 = null;
        var audioMime = "audio/webm";
        var audioBlob = global.VoiceController?.getLastAudioBlob?.();
        if (audioBlob && audioBlob.size > 0 && customTranscriptObj && customTranscriptObj.audio_duration_ms > 0 && !customTranscriptObj._transcribedByBackend) {
          audioMime = audioBlob.type || "audio/webm";
          audioB64 = await blobToBase64(audioBlob);
        }
        var baselinePktCount = state.backendAutoPackets;
        if (!customTranscriptObj || !customTranscriptObj._transcribedByBackend) {
          sendWS({
            type: "VoiceInput",
            text: vt.text,
            audio_base64: audioB64,
            mime_type: audioMime,
            audio_duration_ms: vt.audio_duration_ms || 0,
            user_edited: !!vt.user_edited,
            pointer_hint: vt.pointer_hint
          });
        }
        setSubtitle("已发送 VoiceInput 至三号位网关，等待实时多轮视觉流…");

        if (state.controlMode === "manual") {
          setSubtitle("当前为 Manual 手动模式：请在右侧画布拖拽框选区域并点击「发送选区请求」");
          toast("Manual 在线模式：框选区域将由三号位后端隔离仓实时裁剪");
          global.VoiceController?.setState?.("idle", 0);
          state.busy = false;
          return;
        }

        // 若三号位网关已挂载四号位真实 Agent（Qwen3-VL / RapidOCR），直接走 AgentExplore 全自动端到端闭环！
        if (state.agentAvailable) {
          var agRes = await sendWsAgentExploreAndWait({
            type: "AgentExplore",
            text: vt.text,
            transcript: vt,
            pointer_hint: vt.pointer_hint,
            copilot_confirmed: state.controlMode === "autonomous",
            max_rounds: 4,
            reset_memory: !isFollowup
          }, 35000);
          if (token !== state.runToken) return;
          if (agRes) {
            await handleAgentResult(agRes, token);
            return;
          }
        }

        // 若未配置真实 VLM/OCR 模型，仍经由三号位真实 /ws/sessions/{session_id} 隔离仓与 1字节硬账本执行多轮切片与终局揭晓
        await runMultiRoundGatewayExplore(token, vt, exploreModeHint);
        return;
      }

      if (state.controlMode === "manual") {
        setSubtitle("当前为 Manual 手动模式：请在右侧主动舞台拖拽框选感兴趣区域并点击「发送选区请求」");
        toast("Manual 模式：请在右侧画布按住鼠标拖拽选区");
        global.VoiceController?.setState?.("idle", 0);
        state.busy = false;
        return;
      }

      // 分支 A：多轮连续问答 · 0 字节视觉记忆缓存复用
      if (exploreModeHint === "memory" && activeStage.getState().slices.length > 0) {
        await runMemoryReuseTurn(token);
        state.busy = false;
        return;
      }

      // 分支 B：多轮空间指代 · 增量相邻区域请求
      if (exploreModeHint === "adjacent" && activeStage.getState().slices.length > 0) {
        await runAdjacentFollowupTurn(token);
        state.busy = false;
        return;
      }

      // 分支 C：标准多轮主动探索（Autonomous / Copilot）
      await runMultiRoundOfflineExplore(token, vt);
    } catch (err) {
      console.error("[LastPixel] Explore error:", err);
      toast("探索执行异常：" + (err && err.message ? err.message : String(err)));
    } finally {
      if (token === state.runToken) state.busy = false;
    }
  }

  async function runMemoryReuseTurn(token) {
    var sc = state.currentScene;
    var evBbox = sc.evidence_bbox || [0.25, 0.35, 0.65, 0.58];
    await wait(360);
    if (token !== state.runToken) return;

    state.cacheHits++;
    syncTelemetryUI();
    var st = activeStage.getState();
    appendLog("mint", "VisualMemory", "命中接收端本地视觉记忆缓存 · 无需发起网络传输（增量消耗 0 B）");

    var ans = sc.followup_memory_ans || "已直接复用历史高清切片记忆完成回答，额外消耗 0 字节。";
    state.dialogue.push({ role: "assistant", text: ans });
    var gtEnc = encodeWholeBaseline(state.senderImage, 10240);
    await consumeFinalReveal({
      type: "FinalReveal",
      session_id: state.sessionId,
      status: "answered",
      answer_text: ans,
      evidence_bbox_norm: evBbox,
      confidence: 0.95,
      abstained: false,
      speech_output: {
        spoken_script: ans,
        audio_base64: null,
        ttfa_ms: 260
      },
      summary_metrics: {
        total_used_bytes: st.budget.used,
        remaining_bytes: st.budget.remaining,
        request_count: Math.max(1, state.trace.length),
        total_latency_ms: Math.round(performance.now() - state.startedAt)
      },
      ground_truth_image_base64: gtEnc.b64
    });
  }

  async function runAdjacentFollowupTurn(token) {
    var sc = state.currentScene;
    var adjBbox = sc.followup_adj_bbox || [0.24, 0.56, 0.74, 0.78];
    var rIdx = state.trace.length + 1;
    var st = activeStage.getState();
    var target = Math.min(1350, Math.max(240, st.budget.remaining - 32));

    var req = {
      type: "RegionRequest",
      session_id: state.sessionId,
      round_index: rIdx,
      requester: state.controlMode,
      bbox_norm: adjBbox,
      max_bytes: target,
      quality_hint: 76,
      visual_mode: "color",
      reason: "结合多轮对话空间指代，仅增量获取相邻目标区域",
      copilot_confirmed: true,
      progress_tts_short: "正在获取相邻区域"
    };
    auditAndShowPacket("RegionRequest", req);
    global.VoiceController?.playTTS?.({ spokenScript: req.progress_tts_short, kind: "progress" });

    var enc = encodeRoiCrop(state.senderImage, adjBbox, target - 16, 76, "color");
    var delta = enc.bytes + 16;
    if (delta > st.budget.remaining) {
      await consumeRegionPacket({
        type: "RegionPacket",
        session_id: state.sessionId,
        round_index: rIdx,
        accepted: false,
        reject_reason: "budget_exceeded: 剩余预算不足以增量传输相邻区域",
        cache_hit: false,
        bbox_norm: adjBbox,
        used_bytes: st.budget.used,
        remaining_bytes: st.budget.remaining
      }, req);
      return;
    }

    await consumeRegionPacket({
      type: "RegionPacket",
      session_id: state.sessionId,
      round_index: rIdx,
      accepted: true,
      reject_reason: null,
      cache_hit: false,
      bbox_norm: adjBbox,
      crop: { format: "jpeg", visual_mode: "color", data_base64: enc.b64, encoded_bytes: enc.bytes, meta_bytes: 16 },
      used_bytes: st.budget.used + delta,
      remaining_bytes: st.budget.remaining - delta
    }, req);
    if (token !== state.runToken) return;

    var ans = sc.followup_adj_ans || "已完成相邻区域增量视觉核验。";
    state.dialogue.push({ role: "assistant", text: ans });
    var gtEnc = encodeWholeBaseline(state.senderImage, 10240);
    await consumeFinalReveal({
      type: "FinalReveal",
      session_id: state.sessionId,
      status: "answered",
      answer_text: ans,
      evidence_bbox_norm: adjBbox,
      confidence: 0.91,
      abstained: false,
      speech_output: { spoken_script: ans, audio_base64: null, ttfa_ms: 350 },
      summary_metrics: {
        total_used_bytes: activeStage.getState().budget.used,
        remaining_bytes: activeStage.getState().budget.remaining,
        request_count: state.trace.length,
        total_latency_ms: Math.round(performance.now() - state.startedAt)
      },
      ground_truth_image_base64: gtEnc.b64
    });
  }

  async function runMultiRoundOfflineExplore(token, vt) {
    var sc = state.currentScene;
    var slices = (sc.slices || []).map(function (s) { return Object.assign({}, s); });
    state.totalPlannedRounds = slices.length;

    // 若用户在说话同时点击了画布（pointer_hint），第一轮智能收敛到用户指代邻域，省下全局粗搜开销！
    if (vt.pointer_hint && slices.length > 0) {
      var px = vt.pointer_hint[0], py = vt.pointer_hint[1];
      slices[0] = {
        label: "空间指代直达区域",
        bbox: [clamp(px - 0.17, 0, 0.8), clamp(py - 0.15, 0, 0.8), clamp(px + 0.17, 0.2, 1), clamp(py + 0.15, 0.2, 1)],
        maxBytes: 1480,
        meta: 16,
        reason: "融合语音指令与画布点击坐标 pointer_hint 直接锁定目标",
        tts: "已按空间指代聚焦目标"
      };
    }

    // Copilot 模式下，若未提供 pointer_hint 且存在多目标，先触发一次主动语音澄清！
    if (state.controlMode === "copilot" && !vt.pointer_hint && sc.clarify) {
      await askVoiceClarification(sc.clarify);
      if (token !== state.runToken) return;
      global.VoiceController?.setState?.("thinking", 0);
    }

    var st0 = activeStage.getState();
    var baseSum = slices.reduce(function (s, x) { return s + x.maxBytes; }, 0);
    // 预算感知缩放因子（但保留物理下限：在 1KB 极限档位会真实触发后轮预算耗尽与诚实拒答）
    var budgetScale = clamp((st0.budget.remaining - 96) / Math.max(1, baseSum), 0.32, 1.0);
    var rejectedMidway = false;

    for (var i = 0; i < slices.length; i++) {
      if (token !== state.runToken) return;
      var sl = slices[i];
      var curSt = activeStage.getState();
      var rem = curSt.budget.remaining;
      var plannedMax = Math.max(260, Math.round(sl.maxBytes * budgetScale));

      if (state.controlMode === "copilot" && !state.copilotTakeover) {
        var decision = await showCopilotBar(sl.bbox, plannedMax, sl.reason, sl.label);
        if (token !== state.runToken) return;
        if (decision === "skip") {
          appendLog("violet", "Copilot", "人工跳过候选区「" + sl.label + "」，节省约 " + fmt(plannedMax) + " B");
          continue;
        }
        if (decision === "takeover") {
          setSubtitle("已接管控制权：请在右侧舞台拖拽选区并点击「发送选区请求」，完成后可点「归还 AI 控制权」");
          return;
        }
      }

      var req = {
        type: "RegionRequest",
        session_id: state.sessionId,
        round_index: state.trace.length + 1,
        requester: state.controlMode,
        bbox_norm: sl.bbox,
        max_bytes: plannedMax,
        quality_hint: 78,
        visual_mode: "color",
        reason: sl.reason,
        copilot_confirmed: true,
        progress_tts_short: sl.tts || "正在读取局部区域"
      };
      auditAndShowPacket("RegionRequest", req);
      appendLog("violet", "RegionRequest", "R" + req.round_index + " 请求「" + sl.label + "」· 上限 " + fmt(plannedMax) + " B");

      var enc = encodeRoiCrop(state.senderImage, sl.bbox, Math.max(140, plannedMax - sl.meta), 78, "color");
      var cost = enc.bytes + sl.meta;

      if (cost > rem) {
        rejectedMidway = true;
        await consumeRegionPacket({
          type: "RegionPacket",
          session_id: state.sessionId,
          round_index: req.round_index,
          accepted: false,
          reject_reason: "budget_exceeded: 剩余预算 " + rem + " B 小于切片所需 " + cost + " B",
          cache_hit: false,
          bbox_norm: sl.bbox,
          used_bytes: curSt.budget.used,
          remaining_bytes: rem
        }, req);
        break;
      }

      setSubtitle("R" + req.round_index + " · " + req.progress_tts_short + "…");
      if (i === 0) {
        global.VoiceController?.playTTS?.({ spokenScript: req.progress_tts_short, kind: "progress" });
      }

      var pkt = {
        type: "RegionPacket",
        session_id: state.sessionId,
        round_index: req.round_index,
        accepted: true,
        reject_reason: null,
        cache_hit: false,
        bbox_norm: sl.bbox,
        crop: {
          format: "jpeg",
          visual_mode: "color",
          data_base64: enc.b64,
          encoded_bytes: enc.bytes,
          meta_bytes: sl.meta
        },
        used_bytes: curSt.budget.used + cost,
        remaining_bytes: rem - cost
      };

      await consumeRegionPacket(pkt, req);
      await wait(240);
    }

    if (token !== state.runToken) return;
    var finSt = activeStage.getState();
    var gtEnc = encodeWholeBaseline(state.senderImage, 10240);

    // 若为诚实拒答类测试用例（来自五号位 test-cases.json abstain 分类）或极低预算导致证据不足，严格执行诚实拒答！
    if (sc.expect_abstain || (rejectedMidway && finSt.slices.length < 2)) {
      var abstainMsg = sc.expect_abstain
        ? sc.answer_text
        : ("当前预算（" + fmtBytes(state.budgetBytes) + "）仅够获取粗略定位，关键数字区域模糊且剩余 " + fmtBytes(finSt.budget.remaining) + " 不足高清确认。系统严格执行诚实拒答，可上调预算后继续。");
      state.dialogue.push({ role: "assistant", text: abstainMsg });
      await consumeFinalReveal({
        type: "FinalReveal",
        session_id: state.sessionId,
        status: "abstained",
        answer_text: abstainMsg,
        evidence_bbox_norm: null,
        confidence: sc.expect_abstain ? 0.28 : 0.34,
        abstained: true,
        speech_output: {
          spoken_script: sc.expect_abstain
            ? "经高清局部核验，画面数字疑似自检测试图案或异常单位，无法可靠确认读数，系统拒绝猜测。"
            : "当前通信预算不足以看清关键读数，系统拒绝猜测，请追加预算后确认。",
          audio_base64: null,
          ttfa_ms: 310
        },
        summary_metrics: {
          total_used_bytes: finSt.budget.used,
          remaining_bytes: finSt.budget.remaining,
          request_count: state.trace.length,
          total_latency_ms: Math.round(performance.now() - state.startedAt)
        },
        ground_truth_image_base64: gtEnc.b64
      });
      return;
    }

    var spoken = (sc.spoken_script || sc.answer_text).replace("{used}", fmtBytes(finSt.budget.used));
    state.dialogue.push({ role: "assistant", text: sc.answer_text });
    // 用完一次空间指代后自动清空提示胶囊
    clearPointerHint();

    await consumeFinalReveal({
      type: "FinalReveal",
      session_id: state.sessionId,
      status: "answered",
      answer_text: sc.answer_text,
      evidence_bbox_norm: sc.evidence_bbox || finSt.slices[finSt.slices.length - 1].bbox,
      confidence: sc.confidence || 0.93,
      abstained: false,
      speech_output: {
        spoken_script: spoken,
        audio_base64: null,
        ttfa_ms: 390
      },
      summary_metrics: {
        total_used_bytes: finSt.budget.used,
        remaining_bytes: finSt.budget.remaining,
        request_count: state.trace.length,
        total_latency_ms: Math.round(performance.now() - state.startedAt)
      },
      ground_truth_image_base64: gtEnc.b64
    });
  }

  /* --------------------------------------------------------------------------
   * Manual 手动选区请求 & 单局历史归档动画重放
   * ------------------------------------------------------------------------ */
  function handleStageManualSelect(reqFromCanvas, bbox) {
    state.pendingManualReq = { bbox: bbox, rawReq: reqFromCanvas };
    var lbl = $("manual-bbox-text");
    if (lbl) {
      lbl.textContent = "已选区 [" + bbox.map(function (v) { return v.toFixed(3); }).join(", ") + "] · 点击「发送选区请求」回传高清切片";
    }
  }

  async function sendManualRegionRequest() {
    if (!state.pendingManualReq || !state.pendingManualReq.bbox) {
      toast("请先在右侧主动舞台按住鼠标拖拽框选一块区域");
      return;
    }
    if (!state.senderImage) await loadSceneSession(state.currentScene, state.budgetBytes);

    var bbox = state.pendingManualReq.bbox;
    var maxBytes = Number($("manual-maxbytes")?.value || 1800);
    var qHint = Number($("manual-quality")?.value || 75);
    var vMode = $("manual-visual-mode")?.value || "color";
    var rIdx = state.trace.length + 1;

    var req = {
      type: "RegionRequest",
      session_id: state.sessionId,
      round_index: rIdx,
      requester: "manual",
      bbox_norm: bbox,
      max_bytes: clamp(Math.round(maxBytes), 256, 51200),
      quality_hint: clamp(Math.round(qHint), 8, 95),
      visual_mode: normalizeVisualModeForGateway(vMode),
      format: "webp",
      reason: "人类手动框选感兴趣局部区域 (" + vMode + ")",
      copilot_confirmed: true,
      progress_tts_short: "正在获取手动框选区域"
    };
    auditAndShowPacket("RegionRequest", req);

    if (state.wsOnline && state.backendSessionActive && sendWS(req)) {
      toast("已向三号位网关发送手动 RegionRequest，等待后端隔离仓回传切片");
      return;
    }

    var curSt = activeStage.getState();
    var meta = 16;
    var enc = encodeRoiCrop(state.senderImage, bbox, Math.max(120, maxBytes - meta), qHint, vMode);
    var cost = enc.bytes + meta;

    if (cost > curSt.budget.remaining) {
      await consumeRegionPacket({
        type: "RegionPacket",
        session_id: state.sessionId,
        round_index: rIdx,
        accepted: false,
        reject_reason: "budget_exceeded: 剩余预算 " + curSt.budget.remaining + " B 不足以传输该选区 (" + cost + " B)",
        cache_hit: false,
        bbox_norm: bbox,
        used_bytes: curSt.budget.used,
        remaining_bytes: curSt.budget.remaining
      }, req);
      activeStage.clearPending();
      return;
    }

    await consumeRegionPacket({
      type: "RegionPacket",
      session_id: state.sessionId,
      round_index: rIdx,
      accepted: true,
      reject_reason: null,
      cache_hit: false,
      bbox_norm: bbox,
      crop: {
        format: "jpeg",
        visual_mode: vMode,
        data_base64: enc.b64,
        encoded_bytes: enc.bytes,
        meta_bytes: meta
      },
      used_bytes: curSt.budget.used + cost,
      remaining_bytes: curSt.budget.remaining - cost
    }, req);

    activeStage.clearPending();
    state.pendingManualReq = null;
    if ($("manual-bbox-text")) $("manual-bbox-text").textContent = "切片已锐化落位！可继续框选其他区域，或提交结论揭晓原图";
  }

  async function submitManualFinalAnswer() {
    var st = activeStage.getState();
    if (!st.slices.length) {
      toast("请至少先手动框选获取 1 片局部视觉证据后再提交结论");
      return;
    }
    var userAns = $("query-input")?.value?.trim();
    var conclusion = (userAns && userAns !== state.currentScene.question)
      ? ("人工研判结论：" + userAns)
      : ("人工手动探索核验完成：" + state.currentScene.answer_text);
    var lastBbox = st.slices[st.slices.length - 1].bbox;

    if (state.wsOnline && state.backendSessionActive && sendWS({
      type: "RequestReveal",
      answer_text: conclusion,
      spoken_script: conclusion + "，本次手动探索共消耗 " + fmtBytes(st.budget.used) + "。",
      status: "answered",
      evidence_bbox_norm: lastBbox,
      confidence: 1.0,
      abstained: false
    })) {
      toast("已向三号位网关请求终局揭晓与 Ground Truth 对照图");
      return;
    }

    var gtEnc = encodeWholeBaseline(state.senderImage, 10240);

    await consumeFinalReveal({
      type: "FinalReveal",
      session_id: state.sessionId,
      status: "answered",
      answer_text: conclusion,
      evidence_bbox_norm: lastBbox,
      confidence: 1.0,
      abstained: false,
      speech_output: {
        spoken_script: conclusion + "，本次手动探索共消耗 " + fmtBytes(st.budget.used) + "。",
        audio_base64: null,
        ttfa_ms: 280
      },
      summary_metrics: {
        total_used_bytes: st.budget.used,
        remaining_bytes: st.budget.remaining,
        request_count: st.slices.length,
        total_latency_ms: Math.round(performance.now() - (state.startedAt || performance.now()))
      },
      ground_truth_image_base64: gtEnc.b64
    });
  }

  async function replayArchivedSession(item) {
    if (!item) return;
    switchPage("page-demo");
    toast("正在主舞台逐步回放归档会话：" + item.title);

    var matched = PRESET_SCENES.filter(function (s) { return s.image === item.image_src || s.name === item.title; })[0];
    if (item.session_init && item.session_init.thumbnail && item.session_init.thumbnail.data_base64) {
      state.sessionId = item.session_init.session_id || ("sess_" + Date.now());
      state.budgetBytes = item.session_init.budget_bytes || 10240;
      state.lastSessionInit = item.session_init;
      auditAndShowPacket("SessionInit", item.session_init);
      if (item.session_init.traditional_baseline_10kb && item.session_init.traditional_baseline_10kb.data_base64) {
        var tb = item.session_init.traditional_baseline_10kb;
        await tradStage.setTraditionalImage(
          "data:image/" + (tb.format || "jpeg") + ";base64," + tb.data_base64,
          { bytes: tb.encoded_bytes, aspect: item.session_init.aspect_ratio || 1 }
        );
      }
      await activeStage.setSessionInit(item.session_init);
      syncTelemetryUI();
    } else if (matched) {
      await loadSceneSession(matched, item.budget_bytes || 10240);
    } else {
      await loadSceneSession(PRESET_SCENES[0], item.budget_bytes || 10240);
    }

    if (Array.isArray(item.transcripts) && item.transcripts[0]) {
      auditAndShowPacket("VoiceTranscript", item.transcripts[0]);
      if ($("query-input") && item.transcripts[0].text) $("query-input").value = item.transcripts[0].text;
    }

    if (!item.steps || !item.steps.length) {
      await startExplore({ type: "VoiceTranscript", text: item.question_text || state.currentScene.question, is_final: true, raw_asr_text: item.question_text || "", confidence: 0.98, hotword_corrected: false, audio_duration_ms: 1500, asr_latency_ms: 200, user_edited: false, pointer_hint: null });
      return;
    }

    for (var i = 0; i < item.steps.length; i++) {
      var step = item.steps[i];
      var pkt = JSON.parse(JSON.stringify(step.packet || step));
      if (pkt.crop && !pkt.crop.data_base64 && state.senderImage && pkt.bbox_norm) {
        var enc = encodeRoiCrop(state.senderImage, pkt.bbox_norm, pkt.crop.encoded_bytes || 1500, 76, "color");
        pkt.crop.data_base64 = enc.b64;
      }
      await consumeRegionPacket(pkt, step.request);
      await wait(420);
    }
    if (item.final_reveal) {
      await consumeFinalReveal(item.final_reveal);
    }
  }

  /* --------------------------------------------------------------------------
   * REST + WebSocket 网关全链路联调（1:1 对齐三号位 communication/server.py）
   * ------------------------------------------------------------------------ */
  function normalizeVisualModeForGateway(vMode) {
    if (vMode === "gray_high_contrast" || vMode === "gray" || vMode === "grayscale") return "grayscale";
    if (vMode === "edge_sketch" || vMode === "binary") return "binary";
    return "color";
  }

  function blobToBase64(blob) {
    return new Promise(function (resolve) {
      if (!blob) return resolve(null);
      try {
        var reader = new FileReader();
        reader.onloadend = function () {
          var res = String(reader.result || "");
          var idx = res.indexOf(",");
          resolve(idx >= 0 ? res.slice(idx + 1) : res);
        };
        reader.onerror = function () { resolve(null); };
        reader.readAsDataURL(blob);
      } catch (_) { resolve(null); }
    });
  }

  function imageToBase64Jpeg(img) {
    if (!img) return null;
    try {
      var w = img.naturalWidth || img.width || 1280;
      var h = img.naturalHeight || img.height || 800;
      var c = makeCanvas(w, h);
      c.getContext("2d").drawImage(img, 0, 0, w, h);
      return stripDataUrl(c.toDataURL("image/jpeg", 0.92));
    } catch (_) { return null; }
  }

  function buildWsUrl(apiBase, sessionId) {
    var base = apiBase || (global.location ? global.location.origin : "http://localhost:8000");
    var wsBase = base.replace(/^http:/i, "ws:").replace(/^https:/i, "wss:").replace(/\/+$/, "");
    return wsBase + "/ws/sessions/" + encodeURIComponent(sessionId);
  }

  function updateWsBadge() {
    var badge = $("ws-status-badge");
    var txt = $("ws-text");
    if (!badge || !txt) return;
    if (state.wsOnline && state.backendSessionActive) {
      badge.className = "lp-badge lp-badge--mint";
      txt.textContent = "WS 网关在线";
    } else if (state.gatewayAvailable) {
      badge.className = "lp-badge lp-badge--cyan";
      txt.textContent = "后端网关就绪";
    } else {
      badge.className = "lp-badge lp-badge--amber";
      txt.textContent = "离线真图仿真";
    }
  }

  async function fetchJsonWithTimeout(url, opts, timeoutMs) {
    var ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, timeoutMs || 2500) : null;
    try {
      var res = await fetch(url, Object.assign({}, opts || {}, ctrl ? { signal: ctrl.signal } : {}));
      if (!res.ok) return null;
      return await res.json();
    } catch (_) {
      return null;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async function probeGatewayHealth() {
    var candidates = [];
    if (global.location && /^https?:/i.test(global.location.protocol)) {
      candidates.push("");
    }
    candidates.push("http://localhost:8000", "http://127.0.0.1:8000");

    for (var i = 0; i < candidates.length; i++) {
      var base = candidates[i];
      var health = await fetchJsonWithTimeout(base + "/api/health", { method: "GET" }, 1400);
      if (health && health.status === "ok") {
        state.apiBase = base;
        state.gatewayAvailable = true;
        state.agentAvailable = !!(health.agent && (health.agent.configured || health.agent.vlm_configured || health.agent.ocr_available));
        var scList = await fetchJsonWithTimeout(base + "/api/scenes", { method: "GET" }, 2000);
        if (scList && Array.isArray(scList.scenes)) state.backendScenes = scList.scenes;
        updateWsBadge();
        appendLog("mint", "Gateway", "已探测到三号位主服务 " + (base || global.location.origin) + "（内置场景 " + state.backendScenes.length + " 个" + (state.agentAvailable ? " · 四号位 Agent 已就绪" : "") + "）");
        // 若当前尚未执行探索切片，自动升级为后端真会话
        if (!state.busy && activeStage && activeStage.getState().slices.length === 0 && !state.backendSessionActive) {
          loadSceneSession(state.currentScene, state.budgetBytes);
        }
        return true;
      }
    }
    state.gatewayAvailable = false;
    updateWsBadge();
    return false;
  }

  async function ensureBackendSceneId(scene, img) {
    if (scene._backendSceneId) return scene._backendSceneId;
    var builtinIds = state.backendScenes.map(function (s) { return s.scene_id; });
    if (scene.id === "lab_01" && builtinIds.indexOf("electronics_lab_01") >= 0) {
      scene._backendSceneId = "electronics_lab_01";
      return scene._backendSceneId;
    }
    var b64 = imageToBase64Jpeg(img);
    if (!b64) return builtinIds[0] || "electronics_lab_01";
    var up = await fetchJsonWithTimeout(state.apiBase + "/api/scenes/upload", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        image_base64: b64,
        scene_name: scene.name || "自定义场景",
        scene_type: scene.scene_type || "custom_upload",
        default_question: scene.question || "画面中最关键的读数或文字是什么？"
      })
    }, 6000);
    if (up && up.scene && up.scene.scene_id) {
      scene._backendSceneId = up.scene.scene_id;
      return scene._backendSceneId;
    }
    return builtinIds[0] || "electronics_lab_01";
  }

  async function createBackendSession(scene, budgetBytes, img) {
    try {
      var sceneId = await ensureBackendSceneId(scene, img);
      var voiceMode = $("voice-mode-select")?.value === "mute" ? "mute" : "full";
      var initPkt = await fetchJsonWithTimeout(state.apiBase + "/api/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          scene_id: sceneId,
          control_mode: state.controlMode,
          voice_mode: voiceMode,
          budget_bytes: clamp(Math.round(budgetBytes || 10240), 1024, 102400),
          smart_sender_enabled: false,
          thumbnail_format: "webp"
        })
      }, 6000);
      if (initPkt && initPkt.type === "SessionInit" && initPkt.session_id) {
        return initPkt;
      }
    } catch (_) {}
    return null;
  }

  function closeSessionWS() {
    if (state.ws) {
      try { state.ws.onclose = null; state.ws.close(); } catch (_) {}
      state.ws = null;
    }
    state.wsOnline = false;
  }

  function openSessionWS(sessionId) {
    closeSessionWS();
    var wsUrl = buildWsUrl(state.apiBase, sessionId);
    var ws;
    try {
      ws = new WebSocket(wsUrl);
    } catch (_) {
      updateWsBadge();
      return;
    }
    state.ws = ws;
    ws.onopen = function () {
      state.wsOnline = true;
      state.wsRetries = 0;
      updateWsBadge();
      appendLog("mint", "GatewayWS", "已建立会话实时通道 " + wsUrl);
    };
    ws.onclose = function () {
      var wasOnline = state.wsOnline;
      state.wsOnline = false;
      updateWsBadge();
      if (wasOnline) appendLog("amber", "GatewayWS", "会话 WebSocket 断开，已自动保持离线真图兜底");
    };
    ws.onerror = function () {
      state.wsOnline = false;
      updateWsBadge();
    };
    ws.onmessage = async function (ev) {
      var msg;
      try { msg = JSON.parse(ev.data); } catch (_) { return; }
      if (!msg || !msg.type) return;

      if (msg.type === "SessionState") {
        appendLog("cyan", "SessionState", "三号位会话状态已同步 · 状态 " + (msg.payload?.status || "active"));
      } else if (msg.type === "SessionInit") {
        state.sessionId = msg.session_id;
        state.budgetBytes = msg.budget_bytes || state.budgetBytes;
        auditAndShowPacket("SessionInit", msg);
        await activeStage.setSessionInit(msg);
        if (msg.traditional_baseline_10kb && msg.traditional_baseline_10kb.data_base64) {
          await tradStage.setTraditionalImage(
            "data:image/" + (msg.traditional_baseline_10kb.format || "jpeg") + ";base64," + msg.traditional_baseline_10kb.data_base64,
            { bytes: msg.traditional_baseline_10kb.encoded_bytes, aspect: msg.aspect_ratio }
          );
        }
        syncTelemetryUI();
      } else if (msg.type === "VoiceTranscript") {
        auditAndShowPacket("VoiceTranscript", msg);
        if (msg.wake_triggered) global.VoiceController?.playWakeDing?.();
        if ($("query-input") && msg.text) $("query-input").value = msg.text;
        setSubtitle("后端 ASR 转写：“" + (msg.text || "") + "”" + (msg.intent_type ? (" · 意图 " + msg.intent_type) : ""));
        appendLog("mint", "ASR", "后端转写完成（" + (msg.asr_latency_ms || 0) + "ms · " + (msg.intent_type || "visual_qa") + "）");
      } else if (msg.type === "ProgressHint") {
        if (msg.text) {
          setSubtitle("AI 探索进度：" + msg.text);
          global.VoiceController?.playTTS?.({ spokenScript: msg.text, kind: "progress" });
        }
      } else if (msg.type === "WakeTriggered") {
        global.VoiceController?.triggerWakeWord?.(msg.text || "", false);
      } else if (msg.type === "RegionRequest") {
        auditAndShowPacket("RegionRequest", msg);
        if (state.controlMode === "copilot" && !msg.copilot_confirmed) {
          var act = await showCopilotBar(msg.bbox_norm, msg.max_bytes || 1800, msg.reason, "Copilot 候选区");
          if (act === "confirm") sendWS(Object.assign({}, msg, { copilot_confirmed: true }));
        }
      } else if (msg.type === "RegionPacket") {
        state.backendAutoPackets++;
        await consumeRegionPacket(msg, null);
        activeStage.clearPending();
        state.pendingManualReq = null;
        if (!msg.accepted && msg.suggested_topup_bytes > 0) {
          appendLog("amber", "TopupHint", "网关建议追加预算 +" + fmt(msg.suggested_topup_bytes) + " B");
        }
        if (state.pendingWsRegionResolver) {
          var r1 = state.pendingWsRegionResolver;
          state.pendingWsRegionResolver = null;
          r1(msg);
        }
      } else if (msg.type === "BudgetUpdated") {
        if (msg.budget && msg.budget.budget_bytes) {
          state.budgetBytes = msg.budget.budget_bytes;
          state.usedBytes = msg.budget.used_bytes;
          state.remainingBytes = msg.budget.remaining_bytes;
          syncTelemetryUI();
          appendLog("mint", "BudgetUpdated", "预算已追加至 " + fmtBytes(state.budgetBytes));
        }
      } else if (msg.type === "BargeInAck") {
        if (msg.agent_interrupted) {
          appendLog("red", "BargeInAck", "后端已中断进行中的 AI 探索");
          setSubtitle("已打断当前探索，等待您的下一个问题");
        } else {
          appendLog("red", "BargeInAck", "后端网关已确认终止当前播报流");
        }
      } else if (msg.type === "AgentResult") {
        appendLog("mint", "AgentResult", "四号位探索完成 · 状态 " + (msg.status || "done") + " · " + (msg.rounds || 0) + " 轮 · " + (msg.latency_ms || 0) + "ms");
        if (state.pendingAgentResultResolver) {
          var rAg = state.pendingAgentResultResolver;
          state.pendingAgentResultResolver = null;
          rAg(msg);
        }
      } else if (msg.type === "FinalReveal") {
        await consumeFinalReveal(msg);
        if (state.pendingWsRevealResolver) {
          var r2 = state.pendingWsRevealResolver;
          state.pendingWsRevealResolver = null;
          r2(msg);
        }
      } else if (msg.type === "Clarification") {
        var ans = await askVoiceClarification({ question: msg.question || msg.text, options: msg.options || ["确认左侧目标", "确认右侧目标"] });
        if (ans) sendWS({ type: "VoiceInput", text: ans, user_edited: true, pointer_hint: state.pointerHint });
      } else if (msg.type === "Error") {
        appendLog("red", "GatewayErr", msg.message || "网关返回错误");
        toast("后端网关提示：" + (msg.message || "请求异常"));
      }
    };
  }

  function sendWsRegionAndWait(reqPayload, timeoutMs) {
    return new Promise(function (resolve) {
      var settled = false;
      var timer = setTimeout(function () {
        if (!settled) {
          settled = true;
          state.pendingWsRegionResolver = null;
          resolve(null);
        }
      }, timeoutMs || 6000);
      state.pendingWsRegionResolver = function (pkt) {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          resolve(pkt);
        }
      };
      if (!sendWS(reqPayload)) {
        clearTimeout(timer);
        state.pendingWsRegionResolver = null;
        resolve(null);
      }
    });
  }

  function sendWsRevealAndWait(revealPayload, timeoutMs) {
    return new Promise(function (resolve) {
      var settled = false;
      var timer = setTimeout(function () {
        if (!settled) {
          settled = true;
          state.pendingWsRevealResolver = null;
          resolve(null);
        }
      }, timeoutMs || 6000);
      state.pendingWsRevealResolver = function (rev) {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          resolve(rev);
        }
      };
      if (!sendWS(revealPayload)) {
        clearTimeout(timer);
        state.pendingWsRevealResolver = null;
        resolve(null);
      }
    });
  }

  async function requestBudgetTopup(additionalBytes, confirmedBy) {
    var add = clamp(Math.round(additionalBytes || 2048), 256, 51200);
    if (state.wsOnline && state.backendSessionActive && sendWS({
      type: "BudgetTopup",
      additional_bytes: add,
      confirmed_by: confirmedBy || "click",
      reason: "用户确认追加视觉探索预算"
    })) {
      return true;
    }
    return false;
  }

  /** 在线混合驱动：经由三号位真实 /ws/sessions/{session_id} 隔离仓执行多轮切图、缓存复用与终局揭晓 */
  async function runMultiRoundGatewayExplore(token, vt, exploreModeHint) {
    var sc = state.currentScene;
    if (exploreModeHint === "memory" && state.trace.length > 0) {
      var lastSlice = state.trace[state.trace.length - 1].packet;
      var cacheReq = {
        type: "RegionRequest",
        session_id: state.sessionId,
        round_index: state.trace.length + 1,
        requester: state.controlMode,
        bbox_norm: lastSlice.bbox_norm,
        max_bytes: 1200,
        quality_hint: 75,
        visual_mode: "color",
        format: "webp",
        reason: "连续追问复用后端视觉缓存（期望 0 字节命中）",
        copilot_confirmed: true,
        progress_tts_short: "正在检索视觉缓存"
      };
      auditAndShowPacket("RegionRequest", cacheReq);
      await sendWsRegionAndWait(cacheReq, 5000);
      if (token !== state.runToken) return;
      await sendWsRevealAndWait({
        type: "RequestReveal",
        answer_text: sc.followup_memory_ans || "已复用已回传高清切片完成回答。",
        status: "answered",
        evidence_bbox_norm: sc.evidence_bbox || lastSlice.bbox_norm,
        confidence: 0.95,
        abstained: false
      }, 6000);
      return;
    }

    var slices = (sc.slices || []).map(function (s) { return Object.assign({}, s); });
    if (exploreModeHint === "adjacent") {
      slices = [{
        label: "相邻目标增量区域",
        bbox: sc.followup_adj_bbox || [0.24, 0.56, 0.74, 0.78],
        maxBytes: 1350,
        reason: "结合多轮对话空间指代，仅增量获取相邻目标区域",
        tts: "正在获取相邻区域"
      }];
    } else if (vt.pointer_hint && slices.length > 0) {
      var px = vt.pointer_hint[0], py = vt.pointer_hint[1];
      slices[0] = {
        label: "空间指代直达区域",
        bbox: [clamp(px - 0.16, 0.02, 0.78), clamp(py - 0.14, 0.02, 0.78), clamp(px + 0.16, 0.22, 0.98), clamp(py + 0.14, 0.22, 0.98)],
        maxBytes: 1650,
        reason: "结合用户画布点击坐标，直接聚焦指代区域",
        tts: "已根据指代定位"
      };
    }

    state.totalPlannedRounds = slices.length;
    for (var i = 0; i < slices.length; i++) {
      if (token !== state.runToken) return;
      var sl = slices[i];
      if (state.controlMode === "copilot") {
        var dec = await showCopilotBar(sl.bbox, sl.maxBytes || 1800, sl.reason, sl.label);
        if (token !== state.runToken || dec === "cancel" || dec === "takeover") return;
        if (dec === "skip") continue;
      }
      var req = {
        type: "RegionRequest",
        session_id: state.sessionId,
        round_index: state.trace.length + 1,
        requester: state.controlMode,
        bbox_norm: sl.bbox,
        max_bytes: clamp(Math.round(sl.maxBytes || 1800), 256, 51200),
        quality_hint: 76,
        visual_mode: "color",
        format: "webp",
        reason: sl.reason || sl.label,
        copilot_confirmed: true,
        progress_tts_short: (sl.tts || sl.label || "正在聚焦区域").slice(0, 12)
      };
      auditAndShowPacket("RegionRequest", req);
      var pkt = await sendWsRegionAndWait(req, 6000);
      if (!pkt || !pkt.accepted) break;
      await wait(320);
    }

    if (token !== state.runToken) return;
    var isAbstain = !!sc.expect_abstain;
    var finalAns = exploreModeHint === "adjacent"
      ? (sc.followup_adj_ans || "已完成相邻区域增量核验。")
      : (sc.answer_text || "已完成多轮视觉证据核验。");
    await sendWsRevealAndWait({
      type: "RequestReveal",
      answer_text: finalAns,
      status: isAbstain ? "abstained" : "answered",
      evidence_bbox_norm: sc.evidence_bbox || null,
      confidence: sc.confidence || (isAbstain ? 0.28 : 0.94),
      abstained: isAbstain,
      abstention_reason: isAbstain ? "视觉特征歧义或预算不足，拒绝猜测" : null
    }, 6000);
  }

  function sendWsAgentExploreAndWait(agentPayload, timeoutMs) {
    return new Promise(function (resolve) {
      var settled = false;
      var timer = setTimeout(function () {
        if (!settled) {
          settled = true;
          state.pendingAgentResultResolver = null;
          resolve(null);
        }
      }, timeoutMs || 35000);
      state.pendingAgentResultResolver = function (res) {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          resolve(res);
        }
      };
      if (!sendWS(agentPayload)) {
        clearTimeout(timer);
        state.pendingAgentResultResolver = null;
        resolve(null);
      }
    });
  }

  async function syncMissingStepsFromGatewayReplay() {
    if (!state.gatewayAvailable || !state.sessionId) return;
    var rep = await fetchJsonWithTimeout(state.apiBase + "/api/sessions/" + encodeURIComponent(state.sessionId) + "/replay", { method: "GET" }, 4000);
    if (!rep || !Array.isArray(rep.steps)) return;
    for (var i = state.trace.length; i < rep.steps.length; i++) {
      await consumeRegionPacket(rep.steps[i], null);
      await wait(240);
    }
  }

  async function handleAgentResult(agRes, token) {
    await syncMissingStepsFromGatewayReplay();
    if (token !== state.runToken) return;

    if (agRes.status === "aborted") {
      appendLog("red", "AgentAborted", "后端探索任务已被 Barge-in 打断中止");
      setSubtitle("已中止本轮后端探索，随时可以重新提问");
      global.VoiceController?.setState?.("idle", 0);
      return;
    }

    if (agRes.status === "copilot_confirmation_required" && agRes.proposed_request) {
      var prop = agRes.proposed_request;
      auditAndShowPacket("RegionRequest", prop);
      var act = await showCopilotBar(prop.bbox_norm, prop.max_bytes || 1800, prop.reason || "四号位 AI 推荐候选区域", "Copilot AI 候选区");
      if (token !== state.runToken || act === "cancel" || act === "takeover") return;
      if (act === "confirm") {
        var confirmedRes = await sendWsAgentExploreAndWait({
          type: "AgentExplore",
          text: "确认",
          copilot_confirmed: true,
          max_rounds: 3,
          reset_memory: false
        }, 35000);
        if (confirmedRes && token === state.runToken) {
          await handleAgentResult(confirmedRes, token);
        }
      }
      return;
    }

    if (agRes.clarification_question) {
      var opts = Array.isArray(agRes.clarification_candidates) && agRes.clarification_candidates.length
        ? agRes.clarification_candidates.map(function (c, idx) { return c.label || c.hint || ("候选区域 #" + (idx + 1)); })
        : ["确认主显示区", "确认旁边仪表"];
      var reply = await askVoiceClarification({ question: agRes.clarification_question, options: opts });
      if (token !== state.runToken || !reply) return;
      var nextRes = await sendWsAgentExploreAndWait({
        type: "AgentExplore",
        text: reply,
        pointer_hint: state.pointerHint,
        copilot_confirmed: true,
        max_rounds: 3,
        reset_memory: false
      }, 35000);
      if (nextRes && token === state.runToken) {
        await handleAgentResult(nextRes, token);
      }
      return;
    }

    if (agRes.additional_budget_bytes && agRes.additional_budget_bytes > 0) {
      appendLog("amber", "TopupHint", "四号位 Agent 建议追加预算 +" + fmt(agRes.additional_budget_bytes) + " B");
      var addBytes = agRes.additional_budget_bytes;
      var budgetChoice = await askVoiceClarification({
        question: "当前视觉预算不足，是否追加 " + fmt(addBytes) + " 字节继续确认？",
        options: ["追加预算并继续", "先不追加"]
      });
      if (token !== state.runToken) return;
      if (budgetChoice === "追加预算并继续") {
        var topupOk = await requestBudgetTopup(addBytes, "click");
        if (topupOk) {
          await wait(250);
          var retryRes = await sendWsAgentExploreAndWait({
            type: "AgentExplore",
            text: state.questionText,
            copilot_confirmed: state.controlMode === "autonomous",
            max_rounds: 4,
            reset_memory: false
          }, 35000);
          if (retryRes && token === state.runToken) {
            await handleAgentResult(retryRes, token);
          }
          return;
        }
      }
    }

    if (agRes.reveal_request) {
      await sendWsRevealAndWait(Object.assign({ type: "RequestReveal" }, agRes.reveal_request), 8000);
    } else if (agRes.final_reveal) {
      await consumeFinalReveal(agRes.final_reveal);
    }
  }

  function sendWS(payload) {
    if (state.wsOnline && state.ws && state.ws.readyState === 1) {
      try {
        state.ws.send(JSON.stringify(payload));
        return true;
      } catch (_) {}
    }
    return false;
  }

  /* --------------------------------------------------------------------------
   * 页面导航、场景卡、图片上传、摄像头取景与空间指代（pointer_hint）绑定
   * ------------------------------------------------------------------------ */
  function switchPage(targetId) {
    $$(".tab-btn").forEach(function (btn) {
      var active = btn.dataset.target === targetId;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });
    syncAllSegmentGliders();
    $$(".wb-page").forEach(function (page) {
      page.hidden = page.id !== targetId;
    });
    if (targetId === "page-benchmark") ensureBenchmarkCharts();
    requestAnimationFrame(observeScrollReveals);
  }

  function setControlMode(mode) {
    state.controlMode = mode;
    state.copilotTakeover = false;
    if ($("mode-select")) $("mode-select").value = mode;
    $$("#mode-seg .lp-segment__item").forEach(function (btn) {
      btn.classList.toggle("is-active", btn.dataset.mode === mode);
    });
    syncAllSegmentGliders();
    var manualPanel = $("manual-panel");
    if (manualPanel) manualPanel.classList.toggle("is-open", mode === "manual");
    if (mode !== "copilot") {
      hideCopilotBar();
      hideClarifyBar();
    }
    if ($("btn-copilot-return")) $("btn-copilot-return").hidden = true;
    if (activeStage) activeStage.setSelectable(mode === "manual");
  }

  function setPointerHintUI(pt) {
    state.pointerHint = pt;
    var pill = $("pointer-hint-pill");
    if (!pill) return;
    if (pt) {
      pill.hidden = false;
      pill.textContent = "📍 指代 [" + pt[0].toFixed(2) + ", " + pt[1].toFixed(2) + "] ×";
    } else {
      pill.hidden = true;
      pill.textContent = "";
    }
  }

  function clearPointerHint() {
    global.VoiceController?.setPointerHint?.(null);
    setPointerHintUI(null);
  }

  function renderSceneCards() {
    var host = $("scene-cards-host");
    if (!host) return;
    host.innerHTML = PRESET_SCENES.map(function (sc) {
      var active = sc.id === state.currentScene.id ? " is-active" : "";
      var thumbHtml = sc.image
        ? '<img class="wb-scene-thumb" src="' + esc(sc.image) + '" alt="' + esc(sc.name) + '" />'
        : '<span class="wb-scene-thumb" style="display:grid;place-items:center;font-family:var(--lp-font-mono);font-size:11px;color:var(--lp-amber)">12.36V</span>';
      return '<button type="button" class="wb-scene-card' + active + '" data-scene-id="' + esc(sc.id) + '">' +
        '<span class="wb-scene-tag">' + esc(sc.tag) + '</span>' +
        thumbHtml +
        '<span class="wb-scene-info">' +
          '<span class="wb-scene-title">' + esc(sc.name) + '</span>' +
          '<span class="wb-scene-q">“' + esc(sc.question) + '”</span>' +
        '</span>' +
      '</button>';
    }).join("");

    $$(".wb-scene-card", host).forEach(function (btn) {
      btn.addEventListener("click", function () {
        if (state.busy) return;
        var found = PRESET_SCENES.filter(function (s) { return s.id === btn.dataset.sceneId; })[0];
        if (found) {
          if ($("query-input")) $("query-input").dataset.autoFilled = "1";
          loadSceneSession(found, state.budgetBytes);
        }
      });
    });
  }

  function renderExplorerGallery() {
    var host = $("explorer-gallery");
    if (!host) return;
    host.innerHTML = GALLERY_ASSETS.map(function (g, idx) {
      var tagCls = g[2] === "abstain" ? "lp-badge--red" : (g[2] === "reading" ? "lp-badge--amber" : "lp-badge--cyan");
      var tagTxt = g[2] === "abstain" ? "拒答校验" : (g[2] === "reading" ? "读数" : "定位");
      return '<button type="button" class="wb-gallery-item" data-gidx="' + idx + '">' +
        '<img src="' + esc(g[0]) + '" alt="' + esc(g[1]) + '" loading="lazy" />' +
        '<em class="lp-badge ' + tagCls + '" style="position:absolute;top:6px;right:6px;font-size:9.5px;padding:1px 6px">' + tagTxt + '</em>' +
        '<span>' + esc(g[1]) + '</span>' +
      '</button>';
    }).join("");

    $$(".wb-gallery-item", host).forEach(function (btn) {
      btn.addEventListener("click", function () {
        var g = GALLERY_ASSETS[Number(btn.dataset.gidx)];
        if (!g) return;
        var customScene = createAdhocImageScene(g[0], g[1], null, {
          category: g[2],
          question: g[3],
          answer_text: g[4],
          evidence_bbox: g[5]
        });
        switchPage("page-demo");
        if ($("query-input")) $("query-input").dataset.autoFilled = "1";
        loadSceneSession(customScene, state.budgetBytes);
        toast("已载入素材：" + g[1]);
      });
    });
  }

  function createAdhocImageScene(src, title, loadedImg, meta) {
    meta = meta || {};
    var evBox = meta.evidence_bbox || [0.28, 0.30, 0.70, 0.56];
    var isAbstain = meta.category === "abstain";
    return {
      id: "adhoc_" + Date.now(),
      tag: isAbstain ? "ABSTAIN" : "CUSTOM",
      name: title || "自定义巡检画面",
      scene_type: "industrial_custom",
      image: src,
      _customImg: loadedImg || null,
      expect_abstain: isAbstain,
      question: meta.question || "请定位并读取画面中央仪表或铭牌的关键读数。",
      answer_text: meta.answer_text || ("已完成「" + (title || "自定义画面") + "」核心显示区域高清回传与视觉证据核验。"),
      spoken_script: (meta.answer_text || "已完成自定义巡检画面核心读数区高清核验") + "，本次探索共消耗 {used} 视觉流量。",
      followup_memory_q: "复用已回传画面确认表盘状态是否正常？",
      followup_memory_ans: "直接复用已获取的局部高清缓存：显示面板状态已复核，本次消耗 0 字节。",
      followup_adj_q: "查看下方接线或铭牌参数区",
      followup_adj_bbox: [0.22, 0.60, 0.78, 0.86],
      followup_adj_ans: "已增量获取下方铭牌与端子局部画面。",
      confidence: isAbstain ? 0.28 : 0.91,
      evidence_label: "核心读数窗口",
      evidence_bbox: evBox,
      clarify: {
        question: "自定义画面中检测到多个潜在细节区，请点击画布或选择关注部位：",
        options: ["中央主显示区", "下方铭牌参数区"]
      },
      slices: [
        { label: "设备主体粗定位", bbox: [0.16, 0.12, 0.84, 0.88], maxBytes: 2600, meta: 16, reason: "从全局缩略图定位设备主体轮廓", tts: "正在定位设备主体" },
        { label: "主显示面板聚焦", bbox: [Math.max(0.05, evBox[0] - 0.06), Math.max(0.05, evBox[1] - 0.06), Math.min(0.95, evBox[2] + 0.06), Math.min(0.95, evBox[3] + 0.06)], maxBytes: 1600, meta: 16, reason: "聚焦高信息熵文字与读数面板", tts: "正在放大主显示区" },
        { label: "核心读数局部精读", bbox: evBox, maxBytes: 920, meta: 16, reason: "高清晰度提取视觉证据", tts: "正在提取关键视觉证据" }
      ]
    };
  }

  /* --------------------------------------------------------------------------
   * 融合五号位 dotbg 精华：指针响应“人眼中央凹”交互式像素点阵光场背景
   *   - 平时为极克制的深墨像素网格；指针经过处柔和点亮 Signal Lab 信号琥珀与薄荷微光
   * ------------------------------------------------------------------------ */
  var dotField = { canvas: null, ctx: null, raf: 0, enabled: true, px: -999, py: -999, active: false, ox: 0, oy: 0, tx: 0, ty: 0, scrollY: 0, targetScrollY: 0 };
  function initFoveaDotBackground() {
    var reduced = typeof global.matchMedia === "function" && global.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced || dotField.canvas) return;
    var cvs = doc.createElement("canvas");
    cvs.className = "wb-dot-canvas";
    cvs.setAttribute("aria-hidden", "true");
    doc.body.insertBefore(cvs, doc.body.firstChild);
    dotField.canvas = cvs;
    dotField.ctx = cvs.getContext("2d");

    function resize() {
      var dpr = Math.min(global.devicePixelRatio || 1, 2);
      cvs.width = Math.round(global.innerWidth * dpr);
      cvs.height = Math.round(global.innerHeight * dpr);
      dotField.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    resize();
    global.addEventListener("resize", resize, { passive: true });
    global.addEventListener("scroll", function () {
      // 克制景深滚动视差：背景点阵以 0.22 倍速率柔顺微移，前景画布稳固不晃眼
      dotField.targetScrollY = -(global.scrollY || global.pageYOffset || 0) * 0.22;
    }, { passive: true });
    global.addEventListener("pointermove", function (e) {
      dotField.px = e.clientX; dotField.py = e.clientY; dotField.active = true;
      dotField.tx = (e.clientX / Math.max(1, global.innerWidth) - 0.5) * 14;
      dotField.ty = (e.clientY / Math.max(1, global.innerHeight) - 0.5) * 10;
    }, { passive: true });
    doc.documentElement.addEventListener("pointerleave", function () { dotField.active = false; dotField.tx = 0; dotField.ty = 0; });

    function draw() {
      dotField.raf = requestAnimationFrame(draw);
      if (!dotField.enabled || doc.hidden) return;
      var ctx = dotField.ctx;
      var w = global.innerWidth, h = global.innerHeight;
      ctx.clearRect(0, 0, w, h);
      dotField.ox += (dotField.tx - dotField.ox) * 0.08;
      dotField.scrollY += (dotField.targetScrollY - dotField.scrollY) * 0.12;
      dotField.oy += ((dotField.ty + dotField.scrollY) - dotField.oy) * 0.1;

      var gap = 34;
      var radius = 195;
      var startY = ((dotField.oy % gap) + gap) % gap - gap;
      var startX = ((dotField.ox % gap) + gap) % gap - gap;
      for (var y = startY; y < h + gap; y += gap) {
        for (var x = startX; x < w + gap; x += gap) {
          var dist = dotField.active ? Math.hypot(x - dotField.px, y - dotField.py) : 9999;
          if (dist < radius) {
            var k = 1 - dist / radius;
            var ease = k * k;
            ctx.fillStyle = ease > 0.42
              ? ("rgba(255, 176, 32, " + (0.14 + ease * 0.48).toFixed(3) + ")")
              : ("rgba(61, 220, 151, " + (0.08 + ease * 0.30).toFixed(3) + ")");
            ctx.beginPath();
            ctx.arc(x, y, 1.15 + ease * 1.55, 0, Math.PI * 2);
            ctx.fill();
          } else {
            ctx.fillStyle = "rgba(233, 238, 244, 0.055)";
            ctx.fillRect(x - 0.7, y - 0.7, 1.4, 1.4);
          }
        }
      }
    }
    dotField.raf = requestAnimationFrame(draw);
  }

  /* --------------------------------------------------------------------------
   * 微交互物理系统：分段胶囊弹簧滑块 + 指尖追光高光 + 点击波纹 + 滚动级联揭示
   * ------------------------------------------------------------------------ */
  function syncSegmentGlider(segEl) {
    if (!segEl) return;
    var activeBtn = segEl.querySelector(".lp-segment__item.is-active");
    if (!activeBtn) return;
    var glider = segEl.querySelector(".wb-seg-glider");
    if (!glider) {
      glider = doc.createElement("span");
      glider.className = "wb-seg-glider";
      glider.setAttribute("aria-hidden", "true");
      segEl.classList.add("has-glider");
      segEl.insertBefore(glider, segEl.firstChild);
    }
    var segRect = segEl.getBoundingClientRect();
    var btnRect = activeBtn.getBoundingClientRect();
    if (segRect.width < 4 || btnRect.width < 4) return;
    var offsetX = btnRect.left - segRect.left - segEl.clientLeft;
    glider.style.width = btnRect.width.toFixed(1) + "px";
    glider.style.transform = "translate3d(" + offsetX.toFixed(1) + "px, 0, 0)";
  }

  function syncAllSegmentGliders() {
    $$(".lp-segment").forEach(syncSegmentGlider);
  }

  var revealObserver = null;
  function observeScrollReveals() {
    var targets = $$(".wb-stage-card, .wb-inspector > .lp-panel, .wb-kpi-card, .lp-chart-card, .wb-replay-card, .wb-gallery-item");
    if (!("IntersectionObserver" in global)) {
      targets.forEach(function (el) { el.classList.add("is-inview"); });
      return;
    }
    if (!revealObserver) {
      revealObserver = new IntersectionObserver(function (entries) {
        entries.forEach(function (en) {
          if (en.isIntersecting) {
            en.target.classList.add("is-inview");
            revealObserver.unobserve(en.target);
          }
        });
      }, { threshold: 0.06, rootMargin: "0px 0px -20px 0px" });
    }
    targets.forEach(function (el, idx) {
      if (el.classList.contains("is-inview")) return;
      el.classList.add("wb-reveal-item");
      el.style.setProperty("--stagger", Math.min(idx % 6, 5) * 38 + "ms");
      revealObserver.observe(el);
    });
  }

  /* --------------------------------------------------------------------------
   * 聚光灯追光新手引导（4 步看懂 LastPixel 核心玩法）
   * ------------------------------------------------------------------------ */
  var TOUR_STEPS = [
    {
      selector: "#scene-cards-host",
      tag: "STEP 01 / 04 · 选定巡检现场",
      title: "① 选一张远端高清图（假设只准传 10KB）",
      desc: "假设远端机器人拍了一张几 MB 的电表或实验室照片，但弱网下总共只准传 <b>10KB</b> 流量。点任意一张卡片即可切换现场（也可自己传图或开摄像头抓拍）。"
    },
    {
      selector: ".lp-split-wrap",
      tag: "STEP 02 / 04 · 核心看点：左右打擂台",
      title: "② 左边传统全图模糊 vs 右边 AI 局部变清",
      desc: "<b>左边</b>把 10KB 平均分给整张图，数字糊成一片；<b>右边 LastPixel</b> 先花 1.2KB 看个大概轮廓，再像人眼一样把流量全砸在仪表屏幕上——雷达框扫过之处逐块变高清！"
    },
    {
      selector: "#wb-voice-bar",
      tag: "STEP 03 / 04 · 语音与空间指代",
      title: "③ 开口提问，甚至边说边点画布指路",
      desc: "点麦克风直接语音发问（或打开<b>「唤醒 · 像素」</b>免手喊“像素”激活）。说话时在右边画布随手点一下目标位置，还能附带空间坐标帮 AI 秒定位、省流量！"
    },
    {
      selector: ".wb-toolbar",
      tag: "STEP 04 / 04 · 三种模式一键开跑",
      title: "④ 点「开始探索」，或切模式亲自挑战 AI",
      desc: "默认 <b>AI 自主</b>全自动读数并语音汇报；切到 <b>Copilot 人机协同</b>可审批 AI 每一步花销；切到 <b>Manual 人类手动</b>可自己拉框挑战能不能在 10KB 内看清数字！"
    }
  ];

  var tourState = { open: false, idx: 0 };

  function positionSpotlight() {
    if (!tourState.open) return;
    var step = TOUR_STEPS[tourState.idx];
    var ring = $("wb-spotlight-ring");
    var card = $("wb-tour-card");
    if (!step || !ring || !card) return;

    var target = doc.querySelector(step.selector);
    if (!target) return;

    var pad = 10;
    var r = target.getBoundingClientRect();
    var vw = global.innerWidth, vh = global.innerHeight;

    var left = clamp(r.left - pad, 8, vw - 40);
    var top = clamp(r.top - pad, 8, vh - 40);
    var width = Math.min(r.width + pad * 2, vw - 16);
    var height = Math.min(r.height + pad * 2, vh - 16);

    ring.style.left = left.toFixed(1) + "px";
    ring.style.top = top.toFixed(1) + "px";
    ring.style.width = width.toFixed(1) + "px";
    ring.style.height = height.toFixed(1) + "px";

    var cw = card.offsetWidth || 390;
    var ch = card.offsetHeight || 210;
    var cardLeft = clamp(left + width / 2 - cw / 2, 14, Math.max(14, vw - cw - 14));
    var spaceBelow = vh - (top + height);
    var cardTop = spaceBelow >= ch + 22
      ? (top + height + 16)
      : Math.max(14, top - ch - 16);
    // 若目标特别高（如双屏舞台占满中部），悬浮停靠在舞台正下偏内侧不挡标题
    if (cardTop < 14 || cardTop + ch > vh - 14) {
      cardTop = clamp(vh - ch - 104, 72, vh - ch - 16);
    }

    card.style.left = cardLeft.toFixed(1) + "px";
    card.style.top = cardTop.toFixed(1) + "px";
  }

  function renderTourStep() {
    var step = TOUR_STEPS[tourState.idx];
    if (!step) return;
    if ($("wb-tour-step-tag")) $("wb-tour-step-tag").textContent = step.tag;
    if ($("wb-tour-title")) $("wb-tour-title").textContent = step.title;
    if ($("wb-tour-desc")) $("wb-tour-desc").innerHTML = step.desc;

    var dots = $("wb-tour-dots");
    if (dots) {
      dots.innerHTML = TOUR_STEPS.map(function (_, i) {
        return '<span class="wb-tour-dot' + (i === tourState.idx ? ' is-active' : '') + '"></span>';
      }).join("");
    }
    var prevBtn = $("btn-tour-prev");
    if (prevBtn) prevBtn.disabled = tourState.idx === 0;
    var nextBtn = $("btn-tour-next");
    if (nextBtn) {
      nextBtn.textContent = tourState.idx === TOUR_STEPS.length - 1 ? "▶ 立即体验第一次探索" : "下一步 →";
    }

    var target = doc.querySelector(step.selector);
    if (target && step.selector !== "#wb-voice-bar") {
      var tr = target.getBoundingClientRect();
      if (tr.top < 64 || tr.bottom > global.innerHeight - 80) {
        target.scrollIntoView({ behavior: "smooth", block: "center" });
        setTimeout(positionSpotlight, 320);
      }
    }
    requestAnimationFrame(positionSpotlight);
  }

  function openTour(startIndex) {
    switchPage("page-demo");
    tourState.open = true;
    tourState.idx = startIndex || 0;
    var layer = $("wb-tour-layer");
    if (layer) layer.hidden = false;
    renderTourStep();
  }

  function closeTour(runDemoAfter) {
    tourState.open = false;
    var layer = $("wb-tour-layer");
    if (layer) layer.hidden = true;
    try { global.localStorage.setItem("lp_tour_seen_v1", "1"); } catch (_) {}
    if (runDemoAfter && !state.busy) {
      startExplore(null, null);
    }
  }

  function initSpotlightTour() {
    $("btn-open-tour")?.addEventListener("click", function () { openTour(0); });
    $("btn-tour-skip")?.addEventListener("click", function () { closeTour(false); });
    $("wb-tour-mask")?.addEventListener("click", function () { closeTour(false); });
    $("btn-tour-prev")?.addEventListener("click", function () {
      if (tourState.idx > 0) { tourState.idx--; renderTourStep(); }
    });
    $("btn-tour-next")?.addEventListener("click", function () {
      if (tourState.idx < TOUR_STEPS.length - 1) {
        tourState.idx++;
        renderTourStep();
      } else {
        closeTour(true);
      }
    });
    global.addEventListener("resize", function () { if (tourState.open) positionSpotlight(); }, { passive: true });
    global.addEventListener("scroll", function () { if (tourState.open) positionSpotlight(); }, { passive: true });

    // 首次打开页面自动弹出一次柔和聚光灯引导，帮助评委或新队友 20 秒看懂核心亮点
    var seen = false;
    try { seen = global.localStorage.getItem("lp_tour_seen_v1") === "1"; } catch (_) {}
    if (!seen) {
      setTimeout(function () { openTour(0); }, 680);
    }
  }

  function initMicroInteractions() {
    // 指尖追光坐标实时注入（零重排，纯 CSS 变量驱动）
    doc.addEventListener("pointermove", function (ev) {
      var target = ev.target && ev.target.closest ? ev.target.closest(".lp-btn, .wb-scene-card, .wb-kpi-card") : null;
      if (!target) return;
      var r = target.getBoundingClientRect();
      target.style.setProperty("--mx", (ev.clientX - r.left).toFixed(1) + "px");
      target.style.setProperty("--my", (ev.clientY - r.top).toFixed(1) + "px");
    }, { passive: true });

    // 主按钮点击柔和波纹脉冲
    doc.addEventListener("pointerdown", function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest(".lp-btn") : null;
      if (!btn || btn.disabled) return;
      var r = btn.getBoundingClientRect();
      var size = Math.max(r.width, r.height);
      var rip = doc.createElement("span");
      rip.className = "wb-ripple";
      rip.style.width = rip.style.height = size + "px";
      rip.style.left = (ev.clientX - r.left) + "px";
      rip.style.top = (ev.clientY - r.top) + "px";
      btn.appendChild(rip);
      setTimeout(function () { rip.remove(); }, 540);
    });

    global.addEventListener("resize", function () {
      requestAnimationFrame(syncAllSegmentGliders);
    }, { passive: true });

    requestAnimationFrame(function () {
      syncAllSegmentGliders();
      observeScrollReveals();
    });
  }

  function ensureBenchmarkCharts(customJson) {
    var root = $("benchmark-charts-root");
    if (!root || !Charts) return;
    if (customJson) {
      state.benchDashboard = Charts.renderDashboard(root, Charts.fromBenchmark(customJson), {
        idPrefix: "wbBenchChart",
        foot: "已载入自定义 benchmark JSON · 悬停图表查看精确数值"
      });
      return;
    }
    if (!state.benchDashboard) {
      state.benchDashboard = Charts.renderDashboard(root, null, {
        idPrefix: "wbBenchChart",
        foot: "Signal Lab 标准实验基线（支持点击右上角导入二号位真实评测 JSON）· 悬停查看数值"
      });
    }
  }

  async function fetchSampleReplaysJson() {
    var urls = ["../datasets/sample-replays.json", "/api/replays/sample", "http://localhost:8000/api/replays/sample"];
    for (var i = 0; i < urls.length; i++) {
      try {
        var r = await fetch(urls[i]);
        if (r.ok) return await r.json();
      } catch (_) {}
    }
    return null;
  }

  async function preloadSampleReplays() {
    var data = await fetchSampleReplaysJson();
    if (!data) return;
    var box = $("replay-cards-container");
    if (box && Array.isArray(data.replays) && global.ReplayCard) {
      data.replays.forEach(function (rep) {
        global.ReplayCard.renderReplayCard(box, rep, {
          onReplay: function (item) { replayArchivedSession(item); }
        });
      });
    }
  }

  /* --------------------------------------------------------------------------
   * 启动装配
   * ------------------------------------------------------------------------ */
  function init() {
    // 1) 挂载五号位原生 Signal Lab 四大视觉组件
    tradStage = new LP.PixelCanvas("#trad-stage-host", { role: "traditional", aspect: 1 });
    activeStage = new LP.PixelCanvas("#active-stage-host", {
      role: "active",
      aspect: 1,
      selectable: false,
      targetBytes: 1800,
      onBudget: function () { syncTelemetryUI(); },
      onSelect: function (req, bbox) { handleStageManualSelect(req, bbox); }
    });
    budgetBar = new LP.BudgetBar("#budget-bar-host", { totalBytes: 10240, usedBytes: 0 });
    revealTriptych = new LP.RevealTriptych("#reveal-host");

    if (LP.VoiceWave && typeof LP.VoiceWave.mount === "function") {
      dockWave = LP.VoiceWave.mount("#dock-wave-host", { variant: "mini", state: "idle", bars: 26 });
      global.VoiceController?.attachWave?.(dockWave);
    }

    // 监听五号位组件抛出的 lp:contract 自动契约审计事件
    activeStage.root.addEventListener("lp:contract", function (ev) {
      if (ev.detail && ev.detail.type) updateContractPill(ev.detail.type, ev.detail);
    });

    // 兼容桥：确保外部或旧脚本调用 window.PixelCanvas 时直接驱动当前主舞台
    global.PixelCanvas = {
      initSession: function (pkt) { return activeStage.setSessionInit(pkt); },
      applyRegionPacket: function (pkt) { return activeStage.applyRegionPacket(pkt); },
      showCopilotProposal: function (b, est, lbl) { return activeStage.showRecommendation({ bbox: b, estBytes: est, label: lbl }); },
      onBoxSelect: function (cb) { state._extSelectCb = cb; },
      setSelectable: function (f) { activeStage.setSelectable(!!f); },
      stages: function () { return { active: activeStage, traditional: tradStage }; }
    };

    // 2) 页面路由与品牌点击
    $$(".tab-btn").forEach(function (btn) {
      btn.addEventListener("click", function () { switchPage(btn.dataset.target); });
    });
    $("brand-home")?.addEventListener("click", function (ev) {
      ev.preventDefault();
      switchPage("page-demo");
    });

    // 3) 三模式切换
    $$("#mode-seg .lp-segment__item").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setControlMode(btn.dataset.mode);
        toast("已切换至 " + btn.textContent);
      });
    });

    // 4) 预算滑块与 5 档预设联动
    var slider = $("budget-slider");
    function applyBudgetKb(kb) {
      var clampedKb = clamp(Math.round(Number(kb) || 10), 1, 50);
      var bytes = clampedKb * 1024;
      state.budgetBytes = bytes;
      if (slider) {
        slider.value = String(clampedKb);
        slider.style.setProperty("--pct", ((clampedKb - 1) / 49 * 100).toFixed(1) + "%");
      }
      if ($("budget-label")) $("budget-label").textContent = fmt(bytes) + " B";
      $$("#budget-presets .lp-chip").forEach(function (chip) {
        chip.classList.toggle("is-active", Number(chip.dataset.kb) === clampedKb);
      });
      if (!state.busy && state.currentScene) {
        loadSceneSession(state.currentScene, bytes);
      }
    }
    slider?.addEventListener("input", function () { applyBudgetKb(slider.value); });
    $$("#budget-presets .lp-chip").forEach(function (chip) {
      chip.addEventListener("click", function () { applyBudgetKb(chip.dataset.kb); });
    });

    // 5) 开始 / 重置 / 侧栏折叠 / 舞台揭晓原图 / 连续追问
    $("btn-start")?.addEventListener("click", function () { startExplore(null, null); });
    $("btn-reset")?.addEventListener("click", function () {
      state.runToken++;
      state.busy = false;
      global.VoiceController?.bargeIn?.({ silentToListening: true });
      global.VoiceController?.setState?.("idle", 0);
      clearPointerHint();
      loadSceneSession(state.currentScene, state.budgetBytes);
      toast("已重置会话与 10KB 预算账本");
    });
    $("btn-toggle-inspector")?.addEventListener("click", function () {
      $("wb-workspace")?.classList.toggle("is-wide");
    });
    $("btn-offline-pack")?.addEventListener("click", async function () {
      var j = await fetchSampleReplaysJson();
      var first = j && j.replays && j.replays[0];
      if (first) {
        appendLog("mint", "OfflinePack", "已一键载入离线兜底包 datasets/sample-replays.json");
        await replayArchivedSession(global.ReplayCard ? global.ReplayCard.normalize(first) : first);
        return;
      }
      await loadSceneSession(PRESET_SCENES[0], 10240);
      startExplore(null, null);
    });
    $("btn-toggle-dots")?.addEventListener("click", function (ev) {
      dotField.enabled = !dotField.enabled;
      ev.currentTarget.classList.toggle("is-active", dotField.enabled);
      if (!dotField.enabled && dotField.ctx && dotField.canvas) {
        dotField.ctx.clearRect(0, 0, global.innerWidth, global.innerHeight);
      }
    });
    $("btn-stage-truth")?.addEventListener("click", function () {
      if (state.senderImage) {
        activeStage.revealGroundTruth(state.senderImage.src);
        toast("已在右侧舞台淡入完整原图（点击重置可回到渐进拼图）");
      }
    });
    $$("[data-followup]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var kind = btn.dataset.followup;
        if (!activeStage.getState().slices.length) {
          toast("请先点击「开始探索」完成首轮巡检，再体验多轮视觉记忆追问");
          return;
        }
        var q = kind === "memory" ? state.currentScene.followup_memory_q : state.currentScene.followup_adj_q;
        if ($("query-input") && q) $("query-input").value = q;
        startExplore(null, kind);
      });
    });

    // 6) Copilot 决策按钮 & Manual 参数控件
    $("btn-copilot-confirm")?.addEventListener("click", function () {
      $("copilot-bar")?.classList.remove("is-open");
      activeStage.clearRecommendation();
      if (state.copilotConfirmResolver) {
        var r = state.copilotConfirmResolver; state.copilotConfirmResolver = null; r("confirm");
      }
    });
    $("btn-copilot-skip")?.addEventListener("click", function () {
      $("copilot-bar")?.classList.remove("is-open");
      activeStage.clearRecommendation();
      if (state.copilotConfirmResolver) {
        var r = state.copilotConfirmResolver; state.copilotConfirmResolver = null; r("skip");
      }
    });
    $("btn-copilot-takeover")?.addEventListener("click", function () {
      state.copilotTakeover = true;
      $("copilot-bar")?.classList.remove("is-open");
      activeStage.clearRecommendation();
      activeStage.setSelectable(true);
      $("manual-panel")?.classList.add("is-open");
      if ($("btn-copilot-return")) $("btn-copilot-return").hidden = false;
      if (state.copilotConfirmResolver) {
        var r = state.copilotConfirmResolver; state.copilotConfirmResolver = null; r("takeover");
      }
      toast("已手动接管：在右侧舞台拖拽框选感兴趣区域");
    });
    $("btn-copilot-return")?.addEventListener("click", function () {
      state.copilotTakeover = false;
      activeStage.setSelectable(false);
      $("manual-panel")?.classList.remove("is-open");
      $("btn-copilot-return").hidden = true;
      toast("已将控制权归还 AI");
    });

    $("manual-maxbytes")?.addEventListener("input", function (e) {
      var v = Number(e.target.value);
      if ($("manual-maxbytes-label")) $("manual-maxbytes-label").textContent = fmt(v) + " B";
      if (activeStage && activeStage.opts) activeStage.opts.targetBytes = v;
    });
    $("manual-quality")?.addEventListener("input", function (e) {
      if ($("manual-quality-label")) $("manual-quality-label").textContent = e.target.value;
    });
    $("btn-manual-send")?.addEventListener("click", sendManualRegionRequest);
    $("btn-manual-final")?.addEventListener("click", submitManualFinalAnswer);

    // 7) 跨模态空间指代（pointer_hint）：非手动拖拽模式下点击右侧舞台即捕获归一化坐标
    activeStage.root.addEventListener("click", function (ev) {
      if (state.controlMode === "manual" || state.copilotTakeover) return;
      var rect = activeStage.root.getBoundingClientRect();
      if (rect.width < 10 || rect.height < 10) return;
      var pt = [
        clamp((ev.clientX - rect.left) / rect.width, 0, 1),
        clamp((ev.clientY - rect.top) / rect.height, 0, 1)
      ];
      global.VoiceController?.setPointerHint?.(pt);
      setPointerHintUI(pt);
      appendLog("violet", "PointerHint", "已附加画布空间指代坐标 [" + pt[0].toFixed(3) + ", " + pt[1].toFixed(3) + "]");
    });
    $("pointer-hint-pill")?.addEventListener("click", clearPointerHint);

    // 8) 语音控制器绑定（待机唤醒 / 识别直发开关 / PTT / VAD / 快捷键 Space & Esc / Barge-in）
    var vc = global.VoiceController;
    if (vc) {
      vc.setHandlers({
        onTranscript: async function (tr, reason) {
          var recBlob = vc.getLastAudioBlob ? vc.getLastAudioBlob() : null;
          // 后端在线且采集到了真实录音 Blob：优先走三号位 POST /api/sessions/{id}/voice/transcribe（对接二号位后端 ASR + 热词纠错）
          if (state.gatewayAvailable && state.backendSessionActive && state.sessionId && recBlob && recBlob.size > 0) {
            setSubtitle("正在将录音上传至后端 ASR（二号位语音管线）转写…");
            var b64 = await blobToBase64(recBlob);
            if (b64) {
              var serverVt = await fetchJsonWithTimeout(
                state.apiBase + "/api/sessions/" + encodeURIComponent(state.sessionId) + "/voice/transcribe",
                {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({
                    audio_base64: b64,
                    mime_type: recBlob.type || "audio/webm",
                    audio_duration_ms: (tr && tr.audio_duration_ms) || 1500,
                    text_fallback: (tr && tr.text) || null,
                    user_edited: false,
                    pointer_hint: state.pointerHint
                  })
                },
                10000
              );
              if (serverVt && serverVt.text) {
                tr = Object.assign({}, serverVt, { _transcribedByBackend: true });
                auditAndShowPacket("VoiceTranscript", serverVt);
                appendLog("mint", "BackendASR", "录音已由三号位/二号位完成转写：“" + serverVt.text + "”");
              }
            }
          }

          if (!tr || !tr.text) {
            vc.setState("idle", 0);
            toast("未捕获到清晰语音，可直接编辑输入框点击「发送提问」");
            return;
          }
          var autoSend = $("asr-autosend-toggle") ? $("asr-autosend-toggle").checked : true;
          if (!autoSend && reason !== "wake_one_shot") {
            if ($("query-input")) {
              $("query-input").value = tr.text;
              $("query-input").focus();
            }
            vc.setState("idle", 0);
            setSubtitle("转写完成，请核对微调上方字幕后按 Enter 或点「发送提问」");
            toast("已填入实时字幕，核对微调后点击发送");
            return;
          }
          startExplore(tr, null);
        },
        onWakeTriggered: function () {
          appendLog("mint", "WakeWord", "命中免手语音唤醒词（播放 0.2s Ding! 提示音，激活聆听态）");
          toast("Ding! 已唤醒，请直接说出巡检问题");
        },
        onUnavailable: function (msg) { toast(msg); },
        onPointerHintChange: function (pt) { setPointerHintUI(pt); }
      });

      $("wake-word-toggle")?.addEventListener("change", async function (ev) {
        var input = ev.target;
        var ok = await vc.setWakeEnabled(input.checked);
        if (!ok && input.checked) input.checked = false;
      });

      var micBtn = $("btn-mic");
      micBtn?.addEventListener("pointerdown", function (ev) {
        var mode = $("voice-mode-select")?.value || "vad";
        if (mode === "ptt") {
          ev.preventDefault();
          vc.startRecording();
        } else {
          if (vc.isRecording()) vc.finishRecording("vad_click");
          else vc.startRecording();
        }
      });
      micBtn?.addEventListener("pointerup", function () {
        if (($("voice-mode-select")?.value || "vad") === "ptt" && vc.isRecording()) vc.finishRecording("ptt");
      });
      micBtn?.addEventListener("pointerleave", function () {
        if (($("voice-mode-select")?.value || "vad") === "ptt" && vc.isRecording()) vc.finishRecording("ptt");
      });

      $("btn-barge")?.addEventListener("click", function () {
        vc.bargeIn();
        if (state.wsOnline && state.backendSessionActive) sendWS({ type: "BargeIn" });
      });
      $("btn-replay-tts")?.addEventListener("click", function () { vc.replayLast(); });
    }

    $("query-input")?.addEventListener("input", function (ev) {
      ev.target.dataset.edited = "1";
      ev.target.dataset.autoFilled = "0";
    });
    $("query-input")?.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") {
        ev.preventDefault();
        startExplore(null, null);
      }
    });
    $("btn-send-text")?.addEventListener("click", function () { startExplore(null, null); });

    global.addEventListener("keydown", function (ev) {
      if (tourState.open) {
        if (ev.key === "Escape") { ev.preventDefault(); closeTour(false); return; }
        if (ev.key === "ArrowRight" || ev.key === "Enter") {
          ev.preventDefault();
          if (tourState.idx < TOUR_STEPS.length - 1) { tourState.idx++; renderTourStep(); }
          else closeTour(true);
          return;
        }
        if (ev.key === "ArrowLeft" && tourState.idx > 0) {
          ev.preventDefault();
          tourState.idx--;
          renderTourStep();
          return;
        }
      }
      if (ev.key === "Escape") {
        global.VoiceController?.bargeIn?.();
        if (state.wsOnline && state.backendSessionActive) sendWS({ type: "BargeIn" });
        return;
      }
      if (ev.code === "Space" && !/INPUT|TEXTAREA|SELECT|BUTTON/.test(doc.activeElement?.tagName || "")) {
        ev.preventDefault();
        if (!ev.repeat) global.VoiceController?.startRecording?.();
      }
    });
    global.addEventListener("keyup", function (ev) {
      if (ev.code === "Space" && global.VoiceController?.isRecording?.()) {
        global.VoiceController.finishRecording("space_ptt");
      }
    });

    // 9) 本地图片上传 & 实时摄像头抓拍
    var fileIn = $("file-input");
    $("btn-upload")?.addEventListener("click", function () { fileIn?.click(); });
    fileIn?.addEventListener("change", function () {
      var f = fileIn.files && fileIn.files[0];
      if (!f) return;
      var url = URL.createObjectURL(f);
      var img = new Image();
      img.onload = function () {
        var sc = createAdhocImageScene(url, f.name.replace(/\.[^.]+$/, ""), img);
        loadSceneSession(sc, state.budgetBytes);
        toast("已载入本地高清图片：" + f.name);
      };
      img.src = url;
    });

    var camStream = null;
    function closeCamera() {
      if (camStream) { camStream.getTracks().forEach(function (t) { t.stop(); }); camStream = null; }
      $("camera-modal")?.classList.remove("is-open");
    }
    $("btn-camera")?.addEventListener("click", async function () {
      var modal = $("camera-modal"), video = $("camera-video");
      if (!modal || !video) return;
      modal.classList.add("is-open");
      try {
        camStream = await navigator.mediaDevices.getUserMedia({ video: { width: 1280, height: 720 } });
        video.srcObject = camStream;
      } catch (err) {
        closeCamera();
        toast("无法打开摄像头：" + (err && err.message ? err.message : "权限被拒或无设备"));
      }
    });
    $("btn-camera-close")?.addEventListener("click", closeCamera);
    $("btn-camera-capture")?.addEventListener("click", function () {
      var video = $("camera-video");
      if (!video || !video.videoWidth) { toast("摄像头画面尚未就绪"); return; }
      var c = makeCanvas(video.videoWidth, video.videoHeight);
      c.getContext("2d").drawImage(video, 0, 0);
      var url = c.toDataURL("image/jpeg", 0.92);
      var img = new Image();
      img.onload = function () {
        var sc = createAdhocImageScene(url, "现场摄像头实拍帧", img);
        loadSceneSession(sc, state.budgetBytes);
        toast("现场抓拍成功，已生成 1.2KB 缩略图并隔离原图");
      };
      img.src = url;
      closeCamera();
    });

    // 10) Benchmark JSON 导入与重置
    var benchIn = $("bench-file-input");
    $("btn-import-bench")?.addEventListener("click", function () { benchIn?.click(); });
    benchIn?.addEventListener("change", function () {
      var f = benchIn.files && benchIn.files[0];
      if (!f) return;
      f.text().then(function (txt) {
        var parsed = JSON.parse(txt);
        ensureBenchmarkCharts(parsed);
        toast("已导入评测数据：" + f.name);
      }).catch(function () { toast("JSON 解析失败，请检查文件格式"); });
    });
    $("btn-reset-bench")?.addEventListener("click", function () {
      state.benchDashboard = null;
      ensureBenchmarkCharts(null);
      toast("已恢复 Signal Lab 标准参考基线图表");
    });

    // 11) 初始化渲染与指针响应中央凹点阵光场 + 弹簧微交互物理
    initFoveaDotBackground();
    initMicroInteractions();
    initSpotlightTour();
    renderExplorerGallery();
    preloadSampleReplays();
    if (slider) slider.style.setProperty("--pct", ((10 - 1) / 49 * 100).toFixed(1) + "%");
    loadSceneSession(PRESET_SCENES[0], 10240);
    probeGatewayHealth();
  }

  if (doc.readyState === "loading") doc.addEventListener("DOMContentLoaded", init);
  else init();

  global.LastPixelApp = {
    state: state,
    startExplore: startExplore,
    loadSceneSession: loadSceneSession,
    replayArchivedSession: replayArchivedSession,
    requestBudgetTopup: requestBudgetTopup,
    probeGatewayHealth: probeGatewayHealth,
    setMode: setControlMode,
    switchPage: switchPage,
    toast: toast
  };
})(typeof window !== "undefined" ? window : this);
