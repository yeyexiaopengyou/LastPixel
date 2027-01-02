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
 *   3. 在线自动对接三号位 同源 /ws/demo；离线使用真实工业电表高清图与合成实验室工作台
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
  function requestedBudgetBytes(session, kb) {
    if (session.archived || session.busy || !session.currentScene) return null;
    return clamp(Math.round(Number(kb) || 10), 1, session.currentScene.unverified ? 10 : 50) * 1024;
  }
  function parseCopilotVoiceCommand(rawText) {
    var raw = String(rawText || "").trim();
    var clean = raw.replace(/[，,。！？!?、~～\s"“”'‘’·.]/g, "").toLowerCase();
    if (!clean) return { action: "empty", rawText: raw };

    // 过滤扬声器自播报残余回声（避免把 AI 自己说的“我准备放大…大约消耗…要看这里吗”误判为用户指令）
    if (/(我准备放大|大约消耗|千字节|要看这里吗|建议查看|是否确认)/.test(clean)) {
      return { action: "echo", rawText: raw };
    }

    // 1) 手动框选接管（明确不包含否定前缀“别手动/不手动”）
    if (/(手动|我来|接管|自己选|自己框|人工框|人工选|切手动|takeover|manual)/i.test(clean)
        && !/(不|别|勿|莫)(手动|我来|接管|自己选|自己框|人工)/.test(clean)) {
      return { action: "takeover", rawText: raw };
    }

    // 2) 不确定 / 迟疑 / 暂停（保持待确认态，绝不误触发确认扣费）
    if (/(不确定|不知道|想想|再想想|等一下|等等|稍等|先等等|犹豫|再看看|maybe|wait|holdon|notsure)/i.test(clean)) {
      return { action: "unknown", rawText: raw };
    }

    // 3) 改口重新指路（例如：“不对，看左上角第一个仪表” / “不要这个，看中间那块表电压多少”）
    var hasSpatialOrNewTarget = /(左上|右上|左下|右下|最左|最右|左边|右边|左侧|右侧|上方|下方|中间|中央|第[一二三四五六1-6]|最后一个|倒数第|多少|是什么|哪块|哪个)/.test(clean);
    if (hasSpatialOrNewTarget && clean.length >= 4) {
      var stripped = raw.replace(/^(不对|不是|不要这个|不用这个|不看这个|跳过这个|跳过|算了|不要|不用|不可以|别发送|别发|别看)[，,、。\s]*/, "").trim();
      if (stripped.length >= 3) {
        return { action: "redirect", newQuery: stripped, rawText: raw };
      }
    }

    // 4) 明确否定 / 拒绝 / 跳过（严格优先于确认白名单，拦截“不可以”“别发送”“先别看”等一切否定表达）
    var hasExplicitNegation = /(不可以|不能|不行|不要|不用|不看|不发|不送|不确认|不同意|不批准|不继续|不放大|不对|不是|暂不|别发|别送|别看|别点|别确认|别请求|别继续|^别|勿|莫|跳过|略过|算了|取消|拒绝|否定|^否$|下一个|下一块|换一个|换一块|skip|pass|cancel|stop|reject|deny|don'?t|nope|^no$)/i.test(clean);
    if (hasExplicitNegation) {
      return { action: "skip", rawText: raw };
    }

    if (/[？?]/.test(raw)) return { action: "unknown", rawText: raw };

    // 5) 严格整句白名单确认（禁止子串误匹配，防任何带否定/疑问/模糊语境的句子误触发扣费）
    if (/^(确认|确定|好的|好呀|好吧|好嘞|好|嗯|嗯好|可以|行吧|行的|行|没问题|同意|批准|看吧|看一下|看看|看这|看这里|看这个|放大|放大看|请求|继续|发吧|发送|是的|是|对|没错|ok|okay|yes|sure|confirm|go)$/i.test(clean)) {
      return { action: "confirm", rawText: raw };
    }

    return { action: "unknown", rawText: raw };
  }
  if (!doc && typeof module !== "undefined") {
    module.exports = { requestedBudgetBytes, parseCopilotVoiceCommand };
    return;
  }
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
    imageVersion: 0,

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

    transcripts: [],
    remote: null,
    remoteMode: null,
    remoteRound: 0,
    archived: false,
    truthUrl: null,
    wsOnline: false,
    wsConnecting: false,
    wsWaking: false,
    wsWakeAttempt: 0,
    thinkingTimer: null,
    thinkingStartedAt: 0,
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

    // 真实工业相机高频纹理与实验台细微质感（还原 4K 实拍照片的真实信息熵，避免纯色块在 10KB 整图压缩下失真偏清）
    var seed = 1337;
    function rand() { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; }
    for (var n = 0; n < 7500; n++) {
      var nx = rand() * 1280, ny = rand() * 800;
      ctx.fillStyle = rand() > 0.5 ? "rgba(215,232,255,0.085)" : "rgba(4,8,14,0.13)";
      ctx.fillRect(nx, ny, 1.5 + rand() * 2.5, 1.5 + rand() * 2.5);
    }

    ctx.strokeStyle = "rgba(148,163,184,0.13)";
    ctx.lineWidth = 1;
    for (var gx = 0; gx < 1280; gx += 16) { ctx.beginPath(); ctx.moveTo(gx, 0); ctx.lineTo(gx, 800); ctx.stroke(); }
    for (var gy = 0; gy < 800; gy += 16) { ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(1280, gy); ctx.stroke(); }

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
    if (visualMode === "grayscale") ctx.filter = "grayscale(100%) contrast(145%)";
    else if (visualMode === "binary") ctx.filter = "grayscale(100%) contrast(260%) brightness(110%)";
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
    if ($("btn-stage-zoom")) {
      $("btn-stage-zoom").hidden = st.slices.length === 0;
    }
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

  async function postJSON(url, body) {
    const response = await fetch(url, {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    if (!response.ok) {
      const err = new Error("Gateway " + response.status);
      err.status = response.status;
      throw err;
    }
    return response.json();
  }

  function syncBudgetControls(bytes) {
    var slider = $("budget-slider");
    var clampedKb = bytes / 1024;
    state.budgetBytes = bytes;
    if (slider) {
      slider.value = String(clampedKb);
      slider.style.setProperty("--pct", ((clampedKb - 1) / 49 * 100).toFixed(1) + "%");
    }
    if ($("budget-label")) $("budget-label").textContent = fmt(bytes) + " B";
    var maxKb = state.currentScene && state.currentScene.unverified ? 10 : 50;
    if ($("btn-budget-dec")) $("btn-budget-dec").disabled = clampedKb <= 1;
    if ($("btn-budget-inc")) $("btn-budget-inc").disabled = clampedKb >= maxKb;
    $$("#budget-presets .lp-chip").forEach(function (chip) {
      chip.classList.toggle("is-active", Number(chip.dataset.kb) === clampedKb);
    });
  }

  const options = new URLSearchParams(global.location.search);
  let agentEnabled = options.get("agent") === "1";
  let asrEnabled = options.get("asr") === "1";
  let ttsEnabled = false;
  const agentOptOut = options.get("agent") === "0";
  const asrOptOut = options.get("asr") === "0";
  const experiment = agentEnabled && options.get("experiment") === "1";

  function useBackendSession(scene) {
    return location.pathname.startsWith("/app/") && (!!(scene && scene.unverified) || agentEnabled);
  }

  function setSendingVisual(active, titleText, subText) {
    var btn = $("btn-send-text");
    if (state.thinkingTimer) {
      clearInterval(state.thinkingTimer);
      state.thinkingTimer = null;
    }
    if (!active) {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "发送提问";
      }
      var stageOvOff = $("wb-stage-thinking");
      if (stageOvOff) stageOvOff.hidden = true;
      var host = $("answer-banner-host");
      if (host && host.querySelector(".wb-thinking-card")) {
        host.innerHTML = "";
      }
      return;
    }
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = '<span class="wb-spin" aria-hidden="true"></span>思考中…';
    }
    global.VoiceController?.setState?.("thinking", 0);
    state.thinkingStartedAt = performance.now();
    var safeTitle = titleText || "已发送至云端视觉大模型 · 正在思考定位…";
    var safeSub = subText || "正在分析全局缩略图并规划局部高清切片";
    var stageOv = $("wb-stage-thinking");
    if (stageOv) {
      stageOv.hidden = false;
      if ($("wb-stage-thinking-title")) $("wb-stage-thinking-title").textContent = safeTitle;
      if ($("wb-stage-thinking-sub")) $("wb-stage-thinking-sub").textContent = safeSub;
      if ($("wb-stage-thinking-timer")) $("wb-stage-thinking-timer").textContent = "0.0s";
    }
    var hostEl = $("answer-banner-host");
    if (hostEl) {
      hostEl.innerHTML =
        '<div class="wb-thinking-card" role="status">' +
          '<div class="wb-thinking-main">' +
            '<span class="wb-thinking-dot" aria-hidden="true"></span>' +
            '<div style="min-width:0">' +
              '<div class="wb-thinking-title" id="wb-thinking-title"></div>' +
              '<div class="wb-thinking-sub" id="wb-thinking-sub"></div>' +
            '</div>' +
          '</div>' +
          '<span class="wb-thinking-timer" id="wb-thinking-timer">0.0s</span>' +
        '</div>';
      var tEl = $("wb-thinking-title");
      var sEl = $("wb-thinking-sub");
      if (tEl) tEl.textContent = safeTitle;
      if (sEl) sEl.textContent = safeSub;
      state.thinkingTimer = setInterval(function () {
        var timerEl = $("wb-thinking-timer");
        var stageTimerEl = $("wb-stage-thinking-timer");
        if (!timerEl && !stageTimerEl) {
          clearInterval(state.thinkingTimer);
          state.thinkingTimer = null;
          return;
        }
        var sec = ((performance.now() - state.thinkingStartedAt) / 1000).toFixed(1) + "s";
        if (timerEl) timerEl.textContent = sec;
        if (stageTimerEl) stageTimerEl.textContent = sec;
      }, 200);
    }
  }

  function updateThinkingVisual(subText, titleText) {
    var sEl = $("wb-thinking-sub");
    var tEl = $("wb-thinking-title");
    if (tEl && titleText) tEl.textContent = titleText;
    if (sEl && subText) sEl.textContent = subText;
    if ($("wb-stage-thinking-title") && titleText) $("wb-stage-thinking-title").textContent = titleText;
    if ($("wb-stage-thinking-sub") && subText) $("wb-stage-thinking-sub").textContent = subText;
  }

  async function detectLiveBackendCapabilities(manualRetry) {
    if (!location.pathname.startsWith("/app/")) return false;
    var maxAttempts = manualRetry ? 5 : 4;
    var timeoutMs = 12000;
    state.wsWaking = true;
    state.wsConnecting = true;
    for (var attempt = 1; attempt <= maxAttempts; attempt++) {
      state.wsWakeAttempt = attempt;
      updateWsBadge();
      if (attempt === 1) {
        setSubtitle(manualRetry ? "正在重新连接云端网关…" : "正在唤醒云端网关（冷启动或更新部署约需 10–25 秒）…");
      } else {
        setSubtitle("云端服务正在唤醒或切换新版本，正在第 " + attempt + "/" + maxAttempts + " 次重连…");
        if (manualRetry || attempt === 2) {
          toast("云端网关正在启动中，正在第 " + attempt + "/" + maxAttempts + " 次重连…");
        }
      }
      var ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
      var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, timeoutMs) : null;
      try {
        var res = await fetch("/api/health", {
          cache: "no-store",
          signal: ctrl ? ctrl.signal : undefined
        });
        if (timer) clearTimeout(timer);
        if (res.ok) {
          var health = await res.json();
          if (health && health.gateway) {
            if (!agentOptOut && health.gateway.vlm_configured) agentEnabled = true;
            if (!asrOptOut && health.gateway.asr_configured) asrEnabled = true;
            if (health.gateway.tts_configured) ttsEnabled = true;
          }
          state.wsWaking = false;
          state.wsConnecting = false;
          state.wsWakeAttempt = 0;
          return true;
        }
      } catch (_) {
        if (timer) clearTimeout(timer);
      }
      if (attempt < maxAttempts) {
        await wait(2200 + attempt * 900);
      }
    }
    state.wsWaking = false;
    state.wsConnecting = false;
    state.wsWakeAttempt = 0;
    updateWsBadge();
    setSubtitle("云端网关仍在部署或冷启动中，暂切本地离线仿真（稍等几秒点右上角徽章即可重连）");
    toast("云端服务仍在启动中，请稍等几秒再点右上角「点此重连」");
    return false;
  }

  async function recordedWav(blob) {
    const audio = new OfflineAudioContext(1, 1, 16000);
    const decoded = await audio.decodeAudioData(await blob.arrayBuffer());
    const mono = new OfflineAudioContext(1, decoded.length, 16000);
    const src = mono.createBufferSource();
    src.buffer = decoded;
    src.connect(mono.destination);
    src.start();
    const samples = (await mono.startRendering()).getChannelData(0);
    const bytes = new Uint8Array(44 + samples.length * 2);
    const view = new DataView(bytes.buffer);
    for (const [offset, tag] of [[0,"RIFF"],[8,"WAVEfmt "],[36,"data"]])
      bytes.set(new TextEncoder().encode(tag), offset);
    for (const [offset, value] of [[4,bytes.length-8],[16,16],[24,16000],[28,32000],[40,bytes.length-44]])
      view.setUint32(offset,value,true);
    for (const [offset, value] of [[20,1],[22,1],[32,2],[34,16]])
      view.setUint16(offset,value,true);
    samples.forEach((x,i) => view.setInt16(44+2*i,clamp(x,-1,1)*32767,true));
    let binary = "";
    for (let i=0; i<bytes.length; i+=8192) binary += String.fromCharCode(...bytes.subarray(i,i+8192));
    return {audio_base64:btoa(binary), mime_type:"audio/wav", audio_duration_ms:Math.round(samples.length/16)};
  }

  function setStageSwitching(active, text) {
    var ov = $("wb-stage-switch");
    if (!ov) return;
    if (!active) {
      ov.hidden = true;
      return;
    }
    if (text && $("wb-stage-switch-text")) $("wb-stage-switch-text").textContent = text;
    ov.hidden = false;
  }

  async function ensureUploadedSceneId(scene, img) {
    if (scene._uploadedSceneId) return scene._uploadedSceneId;
    if (scene._uploadPromise) return scene._uploadPromise;
    scene._uploadPromise = (async function () {
      const maxDim = 1280;
      const w0 = img.naturalWidth || img.width || 1280;
      const h0 = img.naturalHeight || img.height || 800;
      const scale = Math.min(1, maxDim / Math.max(w0, h0));
      const canvas = drawScaled(img, Math.round(w0 * scale), Math.round(h0 * scale), "color");
      const uploaded = await postJSON("/api/scenes/upload", {
        image_base64: canvas.toDataURL("image/jpeg", 0.85),
        scene_name: scene.name
      });
      scene._uploadedSceneId = uploaded.scene.scene_id;
      return scene._uploadedSceneId;
    })();
    try {
      return await scene._uploadPromise;
    } finally {
      scene._uploadPromise = null;
    }
  }

  let prewarmStarted = false;
  function invalidateUploadedSceneCache(targetScene) {
    if (targetScene) {
      targetScene._uploadedSceneId = null;
      targetScene._uploadPromise = null;
    }
    PRESET_SCENES.forEach(function (sc) {
      sc._uploadedSceneId = null;
      sc._uploadPromise = null;
    });
    prewarmStarted = false;
  }

  function prewarmPresetScenes() {
    if (prewarmStarted || !agentEnabled || !location.pathname.startsWith("/app/")) return;
    prewarmStarted = true;
    (async function () {
      for (var i = 0; i < PRESET_SCENES.length; i++) {
        var sc = PRESET_SCENES[i];
        if (sc._uploadedSceneId || sc._uploadPromise) continue;
        try {
          var im = await resolveSceneImage(sc);
          await ensureUploadedSceneId(sc, im);
        } catch (_) {}
        await wait(220);
      }
    })();
  }

  var autoReconnectTimer = null;
  async function startUpload(scene, img, version) {
    if (autoReconnectTimer) { clearTimeout(autoReconnectTimer); autoReconnectTimer = null; }
    state.wsConnecting = true;
    updateWsBadge();
    setStageSwitching(true, "正在加载「" + (scene.name || "场景") + "」并连接网关…");
    let sceneId = await ensureUploadedSceneId(scene, img);
    let init;
    try {
      init = await postJSON("/api/sessions", {scene_id:sceneId,
        control_mode:state.controlMode, experiment, budget_bytes:Math.min(10240,state.budgetBytes)});
    } catch (err) {
      // 云端重新部署或休眠重启后，内存图库已清空，旧 _uploadedSceneId 会返回 404 —— 自动清缓存重传图片即可无缝恢复！
      invalidateUploadedSceneCache(scene);
      sceneId = await ensureUploadedSceneId(scene, img);
      init = await postJSON("/api/sessions", {scene_id:sceneId,
        control_mode:state.controlMode, experiment, budget_bytes:Math.min(10240,state.budgetBytes)});
    }
    if (version !== state.runToken) { state.wsConnecting = false; return; }
    state.sessionId = init.session_id;
    state.lastSessionInit = init;
    syncBudgetControls(init.budget_bytes);
    document.querySelector('[data-followup="repeat"]').hidden = init.control_mode !== "autonomous";
    state.remoteMode = init.control_mode;
    const tb = init.traditional_baseline_10kb;
    await tradStage.setTraditionalImage("data:image/"+tb.format+";base64,"+tb.data_base64,
      {bytes:tb.encoded_bytes,aspect:init.aspect_ratio});
    if (version !== state.runToken) return;
    await activeStage.setSessionInit(init);
    if (version !== state.runToken) return;
    setStageSwitching(false);
    activeStage.setSelectable(state.controlMode === "manual");
    syncTelemetryUI();
    prewarmPresetScenes();
    const url = new URL("/ws/sessions/"+init.session_id,location.href);
    url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(url);
    state.remote = ws;
    state.remoteRound = 0;
    state.remotePatches = new Map();
    let copilot = null;
    const current = () => ws === state.remote && init.session_id === state.sessionId;
    function endTurn() {
      if (!current()) return;
      copilot = null;
      hideCopilotBar();
      setSendingVisual(false);
      if (global.VoiceController?.getState?.() === "thinking") {
        global.VoiceController?.setState?.("idle", 0);
      }
      if ($("btn-manual-final")) {
        $("btn-manual-final").disabled = false;
        $("btn-manual-final").textContent = "提交结论并揭晓";
        $("btn-manual-send").disabled = !state.pendingManualReq;
      }
      state.busy = false;
    }
    function failTurn(err) {
      if (!current()) return;
      endTurn();
      appendLog("red", "Gateway", String(err));
      toast("网关请求失败，请重试");
    }
    // Human confirmation must never block the inbound packet queue.
    async function recommend(turn) {
      while (current() && copilot === turn && ws.readyState === 1) {
        const slice = scene.slices[turn.index++];
        if (!slice) {
          copilot = null;
          return declineUpload();
        }
        const choice = await showCopilotBar(slice.bbox,1800,slice.reason,slice.label);
        if (!current() || copilot !== turn || ws.readyState !== 1) return;
        if (choice === "skip") continue;
        if (choice === "takeover") {
          copilot = null;
          setSendingVisual(false);
          state.busy = false;
          return;
        }
        if (choice && typeof choice === "object" && choice.action === "redirect") {
          endTurn();
          if ($("query-input")) $("query-input").value = choice.newQuery;
          return startExplore(buildRedirectTranscript(choice.newQuery), null, null);
        }
        if (choice !== "confirm") return endTurn();
        turn.pending = ++state.remoteRound;
        ws.send(JSON.stringify({type:"RegionRequest", requester:"copilot",
          round_index:turn.pending, bbox_norm:slice.bbox, max_bytes:1800, copilot_confirmed:true}));
        return;
      }
    }
    ws.onerror = () => {
      if (current()) {
        state.wsConnecting = false;
        updateWsBadge();
      }
    };
    ws.onclose = () => {
      if (current()) {
        var wasOnline = state.wsOnline;
        state.wsConnecting = false;
        state.wsOnline = false;
        updateWsBadge();
        endTurn();
        // 若此前在线、因云端更新部署短暂断开且当前空闲，3 秒后自动后台重连一次
        if (wasOnline && !state.busy && !state.isReplayReadonly && location.pathname.startsWith("/app/")) {
          if (autoReconnectTimer) clearTimeout(autoReconnectTimer);
          autoReconnectTimer = setTimeout(async function () {
            autoReconnectTimer = null;
            if (state.wsOnline || state.wsConnecting || state.wsWaking || state.busy) return;
            invalidateUploadedSceneCache(state.currentScene);
            var ok = await detectLiveBackendCapabilities(false);
            if (ok && !state.wsOnline && !state.busy) {
              await loadSceneSession(state.currentScene, state.budgetBytes, { preserveQuery: true });
            }
          }, 3200);
        }
      }
    };
    function askAgent(fields) {
      updateThinkingVisual("视觉大模型正在定位关键区域并规划局部高清切片…");
      ws.send(JSON.stringify({type:"AgentExplore", stream_steps:true, ...fields}));
    }
    async function handleAgent(msg) {
      const proposal = msg.proposed_request;
      if (msg.status === "copilot_confirmation_required" && proposal) {
        updateThinkingVisual("AI 已给出推荐选区 · 请直接语音说「确认 / 跳过 / 我来选」或点击上方按钮", "等待 AI Live 人机协同确认");
        const choice = await showCopilotBar(proposal.bbox_norm, proposal.max_bytes, proposal.reason, proposal.progress_tts_short || "AI 推荐区域");
        if (!current() || ws.readyState !== 1) return;
        if (choice === "confirm") {
          setSendingVisual(true, "已确认选区 · 正在请求高清局部切片…", proposal.reason || "正在按预算裁剪回传");
          return askAgent({copilot_confirmed:true});
        }
        if (choice === "takeover") {
          setSendingVisual(false);
          state.busy = false;
          setSubtitle("已接管控制权：请在右侧主动舞台按住鼠标拖拽框选并点击「发送选区请求」");
          return;
        }
        if (choice && typeof choice === "object" && choice.action === "redirect") {
          endTurn();
          if ($("query-input")) $("query-input").value = choice.newQuery;
          return startExplore(buildRedirectTranscript(choice.newQuery), null, null);
        }
        if (choice === "skip") {
          endTurn();
          var savedTxt = "已跳过本次 AI 推荐选区（节省约 " + fmt(proposal.max_bytes) + " B）· 可直接说出你想查看的位置（如“看左上角第一个表”）";
          $("answer-banner-host").textContent = savedTxt;
          setSubtitle(savedTxt);
          if (isAiLiveEnabled()) {
            speakInteractivePrompt("已跳过，请直接说出你想查看的位置", function () { return !state.busy && !state.archived; }, function () {
              if (!state.busy && !state.archived && isAiLiveEnabled()) {
                global.VoiceController?.startRecording?.();
              }
            });
          }
          return;
        }
        return endTurn();
      }
      if (experiment && msg.additional_budget_bytes > 0) {
        const add = Math.max(1024, Math.ceil(msg.additional_budget_bytes / 1024)*1024);
        if (state.budgetBytes + add <= 51200 && global.confirm("实验会话需要追加 " + add + " B，确认后继续原问题？")) {
          const updated = await postJSON("/api/sessions/"+init.session_id+"/budget/topup",
            {additional_bytes:add, confirmed_by:"click"});
          if (!current()) return;
          syncBudgetControls(updated.budget_bytes);
          activeStage.state.budget.total = updated.budget_bytes;
          syncTelemetryUI();
          return askAgent({transcript:msg.voice_transcript, reset_memory:false});
        }
      }
      if (msg.reveal_request && msg.status !== "clarification_required") {
        ws.send(JSON.stringify({type:"RequestReveal", ...msg.reveal_request}));
        return;
      }
      endTurn();
      if (msg.status === "clarification_required" && msg.clarification_question) {
        var cOpts = (msg.clarification_candidates || []).map(function (c) {
          return c && (c.label || c.hint || c.region_label || c.text) ? String(c.label || c.hint || c.region_label || c.text) : "";
        }).filter(Boolean);
        $("answer-banner-host").textContent = msg.clarification_question;
        var picked = await askVoiceClarification({ question: msg.clarification_question, options: cOpts });
        if (picked && current() && ws.readyState === 1 && !state.busy) {
          var baseQ = (state.questionText || "").trim();
          var mergedQ = baseQ ? (baseQ + "（目标：" + picked + "）") : picked;
          if ($("query-input")) $("query-input").value = mergedQ;
          return startExplore(buildRedirectTranscript(mergedQ), null, null);
        }
        return;
      }
      $("answer-banner-host").textContent = msg.clarification_question || msg.message || "探索已停止";
    }
    let sequence = Promise.resolve();
    ws.onmessage = ev => {
      sequence = sequence.then(async () => {
        if (!current() || ws.readyState !== 1) return;
        const msg = JSON.parse(ev.data);
        switch (msg.type) {
          case "SessionState":
            state.wsConnecting = false;
            state.wsOnline = true;
            updateWsBadge();
            setSubtitle(agentEnabled ? "已接入云端网关 · 视觉大模型与语音服务就绪" : "图片已接入本机网关 · 离线无识别模型");
            break;
          case "VoiceTranscript":
            state.transcripts.push(msg);
            if (msg.text) {
              state.questionText = msg.text;
              if ($("query-input")) $("query-input").value = msg.text;
            }
            auditAndShowPacket(msg.type,msg);
            setSubtitle(msg.text);
            if (agentEnabled && init.control_mode !== "manual") {
              askAgent({transcript:msg});
            } else if (init.control_mode === "copilot") {
              copilot = {index:0, pending:null};
              recommend(copilot).catch(failTurn);
            } else if (init.control_mode === "manual") endTurn();
            break;
          case "AgentResult":
            handleAgent(msg).catch(failTurn);
            break;
          case "RegionPacket":
            updateThinkingVisual("已收到第 " + (msg.round_index || 1) + " 片高清局部（" + fmtBytes(msg.image_bytes) + "），视觉模型正在融合读数…");
            await consumeRegionPacket(msg,null);
            if (!current()) return;
            if (copilot && copilot.pending === msg.round_index) {
              copilot.pending = null;
              recommend(copilot).catch(failTurn);
            } else if (init.control_mode === "manual" || state.copilotTakeover) {
              endTurn();
            }
            break;
          case "ProgressHint":
            setSubtitle(msg.text);
            updateThinkingVisual(msg.text);
            break;
          case "Clarification":
          case "TurnAnswer":
            endTurn();
            $("answer-banner-host").textContent = (msg.message || msg.answer_text) +
              (msg.memory_hit ? " · 复用本会话记忆，新增 0 B" : "") + " · 可继续提问";
            $("btn-confirm-reveal").hidden = msg.type !== "TurnAnswer";
            break;
          case "FinalReveal":
            endTurn();
            state.archived = true;
            await consumeFinalReveal(msg);
            break;
          case "BargeInAck":
            endTurn();
            setSubtitle("⚡ 已打断当前语音播报与探索，可随时重新提问");
            break;
          case "TurnStopped": endTurn(); freezeSession(); break;
          case "Error": endTurn(); toast(msg.message); break;
        }
      }).catch(failTurn);
    };
  }

  function declineUpload() {
    state.remote.send(JSON.stringify({type:"RequestReveal",status:"abstained",abstained:true,
      abstention_reason:"无可用识别模型",answer_text:"证据不足，未识别，无法确认答案。"}));
    state.busy = true;
  }

  function clearSelection() {
    state.pendingManualReq = null;
    clearPointerHint();
    activeStage?.setSelectable(false);
    activeStage?.clearPending();
    $("manual-bbox-text").textContent = "请在当前图重新框选";
    $("btn-manual-send").disabled = true;
    $("btn-manual-final").disabled = false;
    $("btn-confirm-reveal").hidden = true;
  }

  function freezeSession() {
    state.archived = true;
    state.runToken++;
    state.busy = false;
    clearSelection();
  }

  function invalidateImage() {
    clearTimeout(state.budgetDebounceTimer);
    state.budgetDebounceTimer = null;
    state.busy = false;
    setSendingVisual(false);
    clearSelection();
    hideCopilotBar();
    hideClarifyBar();
    state.copilotTakeover = false;
    state.imageVersion++;
    state.sessionId = null;
    state.senderImage = null;
    state.truthUrl = null;
    $("btn-stage-truth").hidden = true;
    state.remote?.close();
    state.remote = null;
    state.wsOnline = false;
    state.wsConnecting = false;
    updateWsBadge();
    state.remotePatches = new Map();
  }

  async function loadSceneSession(scene, budgetBytes, opts) {
    opts = opts || {};
    invalidateImage();
    state.runToken++;
    state.archived = false;
    state.isReplayReadonly = false;
    state.truthUrl = null;
    state.transcripts = [];
    state.busy = false;
    state.currentScene = scene || state.currentScene;
    syncBudgetControls(budgetBytes || state.budgetBytes);
    document.querySelector('[data-followup="repeat"]').hidden = true;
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
    if ($("btn-stage-zoom")) $("btn-stage-zoom").hidden = true;

    $$("#contract-pills [data-contract]").forEach(function (el) { el.className = "lp-badge"; });

    const version = state.runToken;
    updateWsBadge();
    if (useBackendSession(state.currentScene)) {
      setStageSwitching(true, "正在切换「" + (state.currentScene.name || "场景") + "」并初始化会话…");
    }
    const img = await resolveSceneImage(state.currentScene);
    if (version !== state.runToken) return;
    state.senderImage = img;
    if (useBackendSession(state.currentScene)) {
      state.remoteMode = null;
      if (!opts.preserveQuery && $("query-input")) {
        $("query-input").value = state.currentScene.question;
        $("query-input").dataset.autoFilled = "1";
        $("query-input").dataset.edited = "0";
      }
      state.sessionId = null;
      try { await startUpload(state.currentScene, img, state.runToken); }
      catch (e) { state.wsConnecting = false; setStageSwitching(false); updateWsBadge(); toast("上传失败，请检查网关连接"); appendLog("red","Gateway",String(e)); }
      return;
    }
    setStageSwitching(false);
    var iw = img.naturalWidth || img.width;
    var ih = img.naturalHeight || img.height;
    var aspect = Number((iw / ih).toFixed(4));

    var metaBytes = 12;
    var maxThumb = state.budgetBytes <= 1024 ? 460 : Math.min(1260, Math.round(state.budgetBytes * 0.12));
    var thumbEnc = encodeThumbUnder(img, maxThumb);
    var tradEnc = encodeWholeBaseline(img, state.budgetBytes);

    var used = thumbEnc.bytes + metaBytes;
    var rem = Math.max(0, state.budgetBytes - used);
    var sid = "sess_" + Date.now() + "_" + state.imageVersion;
    state.sessionId = sid;

    var sessionInitPkt = {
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
    if (version !== state.runToken) return;
    var tradMeta = $("trad-meta-text");
    if (tradMeta) {
      tradMeta.textContent = tradEnc.fits
        ? ("整图一次性压至 " + fmtBytes(tradEnc.bytes) + " (" + tradEnc.width + "×" + tradEnc.height + "px)")
        : ("整图最低压至 " + fmtBytes(tradEnc.bytes) + " · 极低预算细节严重丢失");
    }

    await activeStage.setSessionInit(sessionInitPkt);
    if (version !== state.runToken) return;
    activeStage.setSelectable(state.controlMode === "manual" || state.copilotTakeover);

    // 默认填充当前场景推荐提问到输入框方便一键体验
    var qIn = $("query-input");
    if (!opts.preserveQuery && qIn && (!qIn.value || qIn.dataset.autoFilled === "1")) {
      qIn.value = state.currentScene.question;
      qIn.dataset.autoFilled = "1";
      qIn.dataset.edited = "0";
    }

    syncTelemetryUI();
    appendLog("cyan", "SessionInit", "会话就绪 · 预算 " + fmt(state.budgetBytes) + " B · 缩略图 " + fmtBytes(used) + " 已入账");
    return sessionInitPkt;
  }

  /* --------------------------------------------------------------------------
   * 核心消费入口：应用 SessionInit / RegionPacket / FinalReveal（在线与离线统一入口）
   * ------------------------------------------------------------------------ */
  async function consumeRegionPacket(pkt, req) {
    if (state.archived && state.remote) return false;
    if (!auditAndShowPacket("RegionPacket", pkt).ok) throw Error("Invalid RegionPacket");
    if (!pkt.accepted) {
      appendLog("red", "HARD REJECT", "网关硬拒绝：" + (pkt.reject_reason || "超出剩余视觉字节预算"));
      toast("超预算硬拒绝：" + (pkt.reject_reason || "剩余字节不足"));
      return false;
    }
    let cachedCrop;
    if (pkt.patch_id || pkt.cache_hit) {
      const key = JSON.stringify([pkt.session_id, pkt.bbox_norm, pkt.crop.format,
                                  pkt.crop.visual_mode, pkt.quality_hint]);
      const saved = state.remotePatches.get(pkt.patch_id);
      if (pkt.session_id !== state.sessionId) throw Error("Wrong session");
      if (pkt.cache_hit) {
        if (!saved || saved.key !== key) throw Error("Unknown or mismatched patch");
        cachedCrop = saved.crop;
        state.cacheHits++;
      } else {
        if (saved) throw Error("Duplicate patch ID");
        state.remotePatches.set(pkt.patch_id, {key, crop: {...pkt.crop}});
      }
    }
    state.trace.push({ request: req || null, packet: pkt });
    const version = state.imageVersion;
    await activeStage.applyRegionPacket(pkt, {cachedCrop});
    if (version !== state.imageVersion) return false;
    syncTelemetryUI();
    appendLog(
      pkt.cache_hit ? "mint" : "amber",
      "RegionPacket",
      "R" + pkt.round_index + (pkt.cache_hit ? " · 视觉记忆命中 0 B" : (" · 切片 " + fmtBytes((pkt.crop?.encoded_bytes || 0) + (pkt.crop?.meta_bytes || 0)))) +
        " · 剩余 " + fmtBytes(pkt.remaining_bytes)
    );
    return true;
  }

  function coversEvidence(box, trace) {
    if (!Array.isArray(box) || box.length !== 4 || !box.every(Number.isFinite)) return false;
    const [left, top, right, bottom] = box;
    if (!(0 <= left && left < right && right <= 1 && 0 <= top && top < bottom && bottom <= 1)) return false;
    const regions = trace.filter(({packet:p}) => p.accepted && !p.cache_hit)
      .map(({packet}) => packet.bbox_norm).sort((a,b) => a[1] - b[1]);
    const edges = new Set([left, right]);
    for (const [x1,,x2] of regions) {
      if (x1 < right && x2 > left) edges.add(Math.max(left,x1)).add(Math.min(right,x2));
    }
    const xs = [...edges].sort((a,b) => a-b);
    for (let i = 1; i < xs.length; i++) {
      let covered = top;
      for (const [x1,y1,x2,y2] of regions) {
        if (y1 > covered) break;
        if (x1 <= xs[i-1] && x2 >= xs[i]) covered = Math.max(covered,y2);
      }
      if (covered < bottom) return false;
    }
    return true;
  }

  async function consumeFinalReveal(fr) {
    if (!state.archived && !state.remote) {
      fr = {...fr, simulated:true, local_script:true, confidence:null};
      const box = fr.evidence_bbox_norm;
      if (!fr.abstained && !coversEvidence(box, state.trace)) {
        fr = {...fr, status:"abstained", abstained:true, evidence_bbox_norm:null,
          answer_text:"模拟场景证据不足，无法确认", speech_output:{spoken_script:"",audio_base64:null,ttfa_ms:null}};
      }
    }
    freezeSession();
    setSendingVisual(false);
    if ($("btn-manual-final")) {
      $("btn-manual-final").disabled = false;
      $("btn-manual-final").textContent = "提交结论并揭晓";
    }
    const version = state.imageVersion;
    auditAndShowPacket("FinalReveal", fr);
    state.ttfaMs = fr.speech_output?.audio_base64 ? (fr.speech_output.ttfa_ms ?? null) : null;
    syncTelemetryUI();

    var bannerHost = $("answer-banner-host");
    if (bannerHost) {
      var abst = !!fr.abstained;
      var confBadge = !abst && fr.confidence != null
        ? '<span class="lp-badge lp-badge--amber">置信度 ' + Number(fr.confidence).toFixed(2) + '</span>'
        : "";
      var archiveJumpHtml = !state.isReplayReadonly
        ? '<button type="button" class="lp-btn lp-btn--sm" id="btn-banner-archive" title="查看自动保存的本局探索归档，支持逐步重放或导出 JSON 备份" style="border-color:rgba(61,220,151,0.42);color:var(--lp-mint);white-space:nowrap">📼 已自动归档 · 去回看 / 导出 →</button>'
        : "";
      bannerHost.innerHTML =
        '<div class="wb-answer-banner' + (abst ? ' is-abstained' : '') + '">' +
          '<div class="lp-stack lp-stack--sm" style="flex:1;min-width:240px">' +
            '<div class="lp-row lp-row--wrap">' +
              '<span class="lp-badge ' + (abst ? 'lp-badge--red' : 'lp-badge--mint') + '"><i class="lp-dot"></i>' +
                (fr.local_script ? '模拟脚本 · 本地模拟扣账' : abst ? 'ABSTAINED · 证据不足诚实拒答' : fr.simulated ? 'DEMO · 模拟识别，网关实际扣账' : 'FINAL CONCLUSION · 视觉证据已核验') +
              '</span>' +
              confBadge +
              '<span class="lp-mono lp-dim" style="font-size:11.5px">总消耗 ' + fmtBytes(fr.summary_metrics?.total_used_bytes || state.usedBytes) + ' / ' + fmtBytes(state.budgetBytes) + '</span>' +
            '</div>' +
            '<div style="font-size:15px;font-weight:700">' + esc(fr.answer_text) + '</div>' +
          '</div>' +
          archiveJumpHtml +
        '</div>';
      $("btn-banner-archive")?.addEventListener("click", function () {
        switchPage("page-explorer");
        setTimeout(function () {
          $("replay-cards-container")?.scrollIntoView({ behavior: "smooth", block: "start" });
        }, 80);
      });
    }

    if (fr.evidence_bbox_norm && !fr.abstained) {
      var evDisplayBox = fr.evidence_bbox_norm.slice();
      // 若模型返回的证据框过于扁窄，仅在视觉展示层做极轻微的上下留白防裁字（不改底层契约数据）
      var evH = evDisplayBox[3] - evDisplayBox[1];
      if (evH > 0 && evH < 0.085) {
        var padY = (0.085 - evH) * 0.42;
        evDisplayBox[1] = clamp(evDisplayBox[1] - padY * 0.4, 0, 1);
        evDisplayBox[3] = clamp(evDisplayBox[3] + padY * 1.15, 0, 1);
      }
      activeStage.showEvidence(evDisplayBox, state.currentScene.evidence_label || "关键视觉证据", {
        confidence: fr.confidence
      });
      // 若证据框靠近顶部（与右上角字节 HUD 胶囊重合区），自动将证据标签翻转到框体下方，避免遮挡重叠
      if (evDisplayBox[1] < 0.28 && activeStage._evEl) {
        var evLbl = activeStage._evEl.querySelector(".lp-ov__label");
        if (evLbl) {
          evLbl.style.top = "calc(100% + 6px)";
          evLbl.style.bottom = "auto";
        }
      }
    }

    var gtDataUrl = fr.ground_truth_image_base64
      ? ("data:image/jpeg;base64," + stripDataUrl(fr.ground_truth_image_base64))
      : (state.senderImage ? state.senderImage.src : "");
    state.truthUrl = gtDataUrl;
    var acqUrl = activeStage.renderAcquired({ width: 1024 });
    var evUrl = await renderFramedEvidence(acqUrl, fr.evidence_bbox_norm) || activeStage.renderEvidence({ width: 800 });

    if (revealTriptych && !fr.abstained) {
      await revealTriptych.render(Object.assign({}, fr, {
        groundTruth: gtDataUrl,
        acquiredView: acqUrl,
        evidenceSrc: evUrl,
        evidenceLabel: state.currentScene.evidence_label || "关键证据",
        budgetBytes: state.budgetBytes
      }));
      if (version !== state.imageVersion) return;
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

    if (!state.isReplayReadonly) {
      state.lastTurnContext = {
        sceneId: state.currentScene && state.currentScene.id,
        question: state.questionText || "",
        answerText: fr.answer_text || "",
        spokenScript: (fr.speech_output && fr.speech_output.spoken_script) || fr.answer_text || "",
        abstained: !!fr.abstained
      };
    }

    appendLog(fr.abstained ? "red" : "mint", "FinalReveal", fr.answer_text);
    archiveCurrentSession(fr);
  }

  /** 从 AI 实际接收画布（acqUrl）按平衡 4:3 长焦构图裁出证据特写，并高亮证据框，避免扁细条黑边 */
  async function renderFramedEvidence(acqUrl, bbox) {
    if (!acqUrl || !Array.isArray(bbox) || bbox.length < 4) return "";
    try {
      var img = await LP.loadImage(acqUrl);
      var iw = img.naturalWidth || img.width;
      var ih = img.naturalHeight || img.height;
      if (!iw || !ih) return "";
      var bx1 = clamp(Number(bbox[0]), 0, 1) * iw;
      var by1 = clamp(Number(bbox[1]), 0, 1) * ih;
      var bx2 = clamp(Number(bbox[2]), 0, 1) * iw;
      var by2 = clamp(Number(bbox[3]), 0, 1) * ih;
      var bw = Math.max(24, bx2 - bx1);
      var bh = Math.max(24, by2 - by1);
      var cx = (bx1 + bx2) * 0.5;
      var cy = (by1 + by2) * 0.5;

      // 扩展为平衡的 4:3 特写视窗，至少保留四周舒适上下文
      var viewW = Math.min(iw, Math.max(bw * 1.45, bh * 1.45 * (4 / 3), iw * 0.24));
      var viewH = Math.min(ih, Math.max(bh * 1.65, viewW * (3 / 4)));
      viewW = Math.min(iw, Math.max(viewW, viewH * (4 / 3)));
      var sx = clamp(cx - viewW * 0.5, 0, Math.max(0, iw - viewW));
      var sy = clamp(cy - viewH * 0.5, 0, Math.max(0, ih - viewH));

      var outW = 760;
      var outH = Math.max(1, Math.round(outW * (viewH / Math.max(1, viewW))));
      var c = makeCanvas(outW, outH);
      var ctx = c.getContext("2d");
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(img, sx, sy, viewW, viewH, 0, 0, outW, outH);

      // 在特写画面上绘制精致的琥珀高亮证据框
      var rx = ((bx1 - sx) / viewW) * outW;
      var ry = ((by1 - sy) / viewH) * outH;
      var rw = (bw / viewW) * outW;
      var rh = (bh / viewH) * outH;
      ctx.strokeStyle = "rgba(255, 176, 32, 0.95)";
      ctx.lineWidth = 3;
      ctx.shadowColor = "rgba(255, 176, 32, 0.55)";
      ctx.shadowBlur = 10;
      ctx.strokeRect(rx, ry, rw, rh);
      return c.toDataURL("image/jpeg", 0.92);
    } catch (_) {
      return "";
    }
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
      transcripts: (state.transcripts || []).slice(),
      dialogue: state.dialogue.slice(),
      final_reveal: fr
    };
    global.ReplayCard.renderReplayCard(box, record, {
      onReplay: function (item) { replayArchivedSession(item); }
    });
    if (global.ReplayCard.persist && !global.ReplayCard.persist(global.ReplayCard.normalize(record))) {
      appendLog("amber", "Archive", "浏览器本地存储已满，本局未自动保存，请点卡片「导出 JSON」备份");
    }
  }

  /* --------------------------------------------------------------------------
   * Copilot 推荐确认 & 主动语音澄清等待器（支持 AI Live 全双工实时语音口令交互）
   * ------------------------------------------------------------------------ */
  function isAiLiveEnabled() {
    var tog = $("copilot-ailive-toggle");
    return tog ? !!tog.checked : true;
  }

  function buildRedirectTranscript(queryText) {
    return {
      type: "VoiceTranscript",
      session_id: state.sessionId,
      is_final: true,
      text: queryText,
      raw_asr_text: queryText,
      confidence: null,
      hotword_corrected: false,
      audio_duration_ms: 0,
      input_source: "browser_asr",
      asr_latency_ms: null,
      user_edited: false,
      pointer_hint: state.pointerHint ? [Number(state.pointerHint[0].toFixed(4)), Number(state.pointerHint[1].toFixed(4))] : null
    };
  }

  function setInteractiveLivePill(kind, phase, text) {
    var pill = $(kind === "clarify" ? "clarify-live-pill" : "copilot-live-pill");
    var txtEl = $(kind === "clarify" ? "clarify-live-text" : "copilot-live-text");
    if (!pill || !txtEl) return;
    pill.classList.toggle("is-speaking", phase === "speaking");
    pill.classList.toggle("is-listening", phase === "listening");
    if (text) txtEl.textContent = text;
  }

  var interactiveSpeechSeq = 0;
  var activeSpeakAbortCtrl = null;
  function cancelPendingInteractiveSpeech() {
    interactiveSpeechSeq++;
    if (activeSpeakAbortCtrl) {
      try { activeSpeakAbortCtrl.abort(); } catch (_) {}
      activeSpeakAbortCtrl = null;
    }
  }

  async function speakInteractivePrompt(spokenScript, isActiveFn, onEnd) {
    var vc = global.VoiceController;
    if (!vc || !vc.playTTS) {
      if (typeof onEnd === "function") onEnd(false);
      return;
    }
    cancelPendingInteractiveSpeech();
    var mySeq = interactiveSpeechSeq;
    var b64 = null;
    var normScript = spokenScript;
    // 使用 12s 宽裕超时等待阿里百炼 CosyVoice (longxiaochun_v2) 跨洋合成自然人声，避免 2.8s 过早超时退回浏览器机械音！
    if (ttsEnabled && useBackendSession(state.currentScene) && state.sessionId && !state.archived) {
      var ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
      activeSpeakAbortCtrl = ctrl;
      var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, 12000) : null;
      try {
        var r = await fetch("/api/sessions/" + encodeURIComponent(state.sessionId) + "/voice/speak", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: spokenScript, normalize: true }),
          signal: ctrl ? ctrl.signal : undefined
        });
        if (timer) clearTimeout(timer);
        if (r.ok) {
          var data = await r.json();
          if (data && data.audio_base64) b64 = data.audio_base64;
          if (data && data.spoken_script) normScript = data.spoken_script;
        }
      } catch (_) {
        if (timer) clearTimeout(timer);
      } finally {
        if (activeSpeakAbortCtrl === ctrl) activeSpeakAbortCtrl = null;
      }
    }
    if (mySeq !== interactiveSpeechSeq) return;
    if (typeof isActiveFn === "function" && !isActiveFn()) return;
    vc.playTTS({
      spokenScript: normScript,
      audioBase64: b64,
      kind: "clarify",
      onEnd: function (ok) {
        if (mySeq !== interactiveSpeechSeq) return;
        if (typeof isActiveFn === "function" && !isActiveFn()) return;
        if (typeof onEnd === "function") onEnd(ok);
      }
    });
  }

  async function startInteractiveAutoListen(kind, isActiveFn) {
    if (!isAiLiveEnabled()) {
      setInteractiveLivePill(kind, "idle", "点击开启语音回复 · 或说「确认 / 跳过 / 我来选」");
      return;
    }
    if (typeof isActiveFn === "function" && !isActiveFn()) return;
    var vc = global.VoiceController;
    if (!vc || !vc.startRecording) return;
    setInteractiveLivePill(
      kind,
      "listening",
      kind === "clarify"
        ? "🎙️ AI Live 聆听中 · 请直接说出你要查看的目标"
        : "🎙️ AI Live 聆听中 · 请说「确认」「跳过」「我来选」或改口指路"
    );
    var started = await vc.startRecording({ autoLive: true });
    if (!started && (typeof isActiveFn !== "function" || isActiveFn())) {
      setInteractiveLivePill(kind, "idle", "麦克风未开启 · 可点击按钮或在下方输入「确认 / 跳过」");
    }
  }

  function activateCopilotTakeover(byVoice) {
    state.copilotTakeover = true;
    $("copilot-bar")?.classList.remove("is-open");
    activeStage.clearRecommendation();
    activeStage.setSelectable(true);
    $("manual-panel")?.classList.add("is-open");
    if ($("btn-copilot-return")) $("btn-copilot-return").hidden = false;
    toast(byVoice ? "🎙️ 已语音切换手动接管：请在右侧舞台拖拽框选" : "已手动接管：在右侧舞台拖拽框选感兴趣区域");
  }

  function resolveCopilotChoice(choice) {
    if (!state.copilotConfirmResolver) return false;
    cancelPendingInteractiveSpeech();
    var vc = global.VoiceController;
    if (vc) {
      vc.stopPreemptListener?.();
      if (vc.isSpeaking && vc.isSpeaking()) vc.stop();
      if (vc.isRecording && vc.isRecording()) vc.cancelRecording();
    }
    var bar = $("copilot-bar");
    if (bar) bar.classList.remove("is-open");
    if (activeStage) activeStage.clearRecommendation();
    var r = state.copilotConfirmResolver;
    state.copilotConfirmResolver = null;
    r(choice);
    return true;
  }

  async function transcribeInteractiveBlob(recording) {
    if (!recording || !recording.size || !asrEnabled || !useBackendSession(state.currentScene) || !state.sessionId) {
      return "";
    }
    try {
      var wav = await recordedWav(recording);
      var vt = await postJSON("/api/sessions/" + encodeURIComponent(state.sessionId) + "/voice/transcribe", {
        audio_base64: wav.audio_base64,
        mime_type: wav.mime_type,
        audio_duration_ms: wav.audio_duration_ms,
        input_source: "browser_asr",
        user_edited: false
      });
      return (vt && vt.text ? String(vt.text).trim() : "");
    } catch (_) {
      return "";
    }
  }

  async function tryConsumeInteractiveReply(rawText, recording, fromVoice) {
    if (!state.copilotConfirmResolver && !state.clarifyResolver) return false;
    var text = String(rawText || "").trim();
    if (!text && recording && recording.size > 0) {
      var activeKind = state.copilotConfirmResolver ? "copilot" : "clarify";
      setInteractiveLivePill(activeKind, "speaking", "☁️ 正在云端识别你的语音口令…");
      text = await transcribeInteractiveBlob(recording);
    }

    if (state.copilotConfirmResolver) {
      if (!text) {
        setInteractiveLivePill("copilot", "idle", "未听清语音 · 点此重新说话，或直接说「确认 / 跳过」");
        return true;
      }
      var parsed = parseCopilotVoiceCommand(text);
      if (parsed.action === "confirm") {
        appendLog("mint", "AILive", (fromVoice ? "语音口令确认" : "协同指令确认") + "：“" + text + "” → 执行切片请求");
        toast("✓ 已语音确认选区：“" + text + "”");
        resolveCopilotChoice("confirm");
        return true;
      }
      if (parsed.action === "skip") {
        appendLog("violet", "AILive", (fromVoice ? "语音口令跳过" : "协同指令跳过") + "：“" + text + "”");
        toast("已语音跳过当前推荐选区：“" + text + "”");
        resolveCopilotChoice("skip");
        return true;
      }
      if (parsed.action === "takeover") {
        appendLog("cyan", "AILive", (fromVoice ? "语音口令接管" : "协同指令接管") + "：“" + text + "” → 开启手动框选");
        activateCopilotTakeover(fromVoice);
        resolveCopilotChoice("takeover");
        return true;
      }
      if (parsed.action === "redirect") {
        appendLog("amber", "AILive", "语音改口重新指路：“" + parsed.newQuery + "”");
        toast("🎙️ 已按语音新指令重新定位：“" + parsed.newQuery + "”");
        resolveCopilotChoice(parsed);
        return true;
      }
      if (parsed.action === "echo") {
        setInteractiveLivePill("copilot", "idle", "点此开口说「确认 / 跳过」，或直接点右侧按钮");
        return true;
      }
      setInteractiveLivePill("copilot", "idle", "听到“" + text + "”未匹配口令 · 点此重说「确认 / 跳过」或点右侧按钮");
      toast("未匹配到协同口令（“" + text + "”），可点右侧「✓ 确认请求」或点胶囊重说");
      return true;
    }

    if (state.clarifyResolver) {
      if (!text) {
        setInteractiveLivePill("clarify", "idle", "未听清语音 · 点此重新回答或点击右侧选项");
        return true;
      }
      var opts = state.activeClarifyOptions || [];
      var chosen = text;
      var cleanReply = text.replace(/\s+/g, "").toLowerCase();
      if (opts.length >= 2 && /(第一|1号|一号|前一个|左边)/.test(cleanReply)) chosen = opts[0];
      else if (opts.length >= 2 && /(第二|2号|二号|后一个)/.test(cleanReply)) chosen = opts[1];
      else {
        for (var i = 0; i < opts.length; i++) {
          var oClean = opts[i].replace(/[()（）\s]/g, "").toLowerCase();
          if (oClean.indexOf(cleanReply) >= 0 || cleanReply.indexOf(oClean.slice(0, 4)) >= 0) {
            chosen = opts[i];
            break;
          }
        }
      }
      toast("🎙️ 已接收语音澄清：“" + chosen + "”");
      resolveClarify(chosen);
      return true;
    }
    return false;
  }

  function formatBytesForSpeech(bytes) {
    var b = Math.max(0, Math.round(Number(bytes) || 0));
    if (b >= 1024) {
      var kb = (b / 1024).toFixed(1).replace(/\.0$/, "");
      return "约 " + kb + " 千字节";
    }
    return "约 " + b + " 字节";
  }

  function describeProposalNaturally(bbox, reason, label) {
    var posName = "";
    if (Array.isArray(bbox) && bbox.length >= 4) {
      var cx = (Number(bbox[0]) + Number(bbox[2])) * 0.5;
      var cy = (Number(bbox[1]) + Number(bbox[3])) * 0.5;
      var hPos = cx < 0.36 ? "左" : (cx > 0.64 ? "右" : "中");
      var vPos = cy < 0.38 ? "上" : (cy > 0.64 ? "下" : "中");
      var gridMap = {
        "左上": "画面左上角", "中上": "画面上方中间", "右上": "画面右上角",
        "左中": "画面左侧",   "中中": "画面正中央",   "右中": "画面右侧",
        "左下": "画面左下方", "中下": "画面下方",     "右下": "画面右下方"
      };
      posName = gridMap[hPos + vPos] || "候选区域";
    }
    var rawLbl = String(label || "").trim();
    var cleanLbl = (!rawLbl || /AI\s*推荐|正在定位|正在复核|正在读取|候选区域/.test(rawLbl)) ? "" : rawLbl;
    var nounMatch = String((state.questionText || "") + " " + (reason || "")).match(/(万用表|单相电能表|电子四能表|四能表|电能表|电表|仪表|电源|示波器|液晶屏|显示屏|面板|铭牌|芯片|开关|端子)/);
    var noun = nounMatch ? nounMatch[1] : "局部细节";
    if (cleanLbl) return cleanLbl;
    return posName ? (posName + "的" + noun) : noun;
  }

  function waitForSocketOpen(ws, timeoutMs) {
    if (!ws || ws.readyState === 1) return Promise.resolve(true);
    if (ws.readyState > 1) return Promise.resolve(false);
    return new Promise(function (resolve) {
      var done = false;
      var finish = function (ok) {
        if (done) return;
        done = true;
        clearTimeout(t);
        resolve(ok);
      };
      var t = setTimeout(function () { finish(ws.readyState === 1); }, timeoutMs || 4500);
      ws.addEventListener("open", function () { finish(true); }, { once: true });
      ws.addEventListener("close", function () { finish(false); }, { once: true });
      ws.addEventListener("error", function () { finish(false); }, { once: true });
    });
  }

  /**
   * 多轮口语指代与省略句自动补全（让用户顺嘴说“那左边第一个呢？”、“它是什么模式？”也能被精准理解）
   */
  function enrichConversationalQuery(rawQuery) {
    var q = String(rawQuery || "").trim();
    if (!q) return q;
    // 口语动词柔和标准化，方便后端意图与方位解析
    var normalized = q
      .replace(/瞅一眼|瞄一眼|看眼|瞧瞧/g, "看一下")
      .replace(/走多少字|走了多少度/g, "读数是多少");

    var ctx = state.lastTurnContext;
    if (!ctx || !ctx.question || ctx.sceneId !== (state.currentScene && state.currentScene.id)) {
      return normalized;
    }

    var attrMatch = ctx.question.match(/(直流还是交流|交流还是直流|电能号和右侧占比|电能号|右侧占比|占比|剩余金额|余额|电量|电压|电流|功率|频率|温度|单位|工作模式|模式|读数|数值|型号|状态)/);
    var targetMatch = ctx.question.match(/(单相电能表|电子四能表|四能表|电能表|电表|万用表|电流表|电压表|仪表|示波器|电源|铭牌|芯片|开关|屏幕|面板)/);
    var spatialMatch = ctx.question.match(/(从左往右数?第[一二三四1-4][块个台]?|从右往左数?第[一二三四1-4][块个台]?|左上角第?[一二三四1-4]?[块个台]?|右上角第?[一二三四1-4]?[块个台]?|左下角|右下角|最左边|最右边|左边第?[一二三四1-4]?[块个台]?|右边第?[一二三四1-4]?[块个台]?|上方中间|下方中间|中间那?[块个台]?|第[一二三四1-4][块个台])/);

    var prevAttr = attrMatch ? attrMatch[1] : "读数";
    var prevTarget = targetMatch ? targetMatch[1] : "仪表";
    var prevSpatial = spatialMatch ? spatialMatch[1] : "";

    var hasExplicitAttr = /(电压|电流|功率|频率|温度|单位|模式|读数|数值|型号|状态|电能号|占比|余额|金额|电量|度数|是什么|多少)/.test(normalized);
    var hasNewSpatial = /(左上|右上|左下|右下|最左|最右|左边|右边|左侧|右侧|左手边|右手边|上方|下方|中间|中央|正中|旁边|第[一二三四1-4]|最后一个|倒数)/.test(normalized);

    // 情况 A：省略属性追问新方位，例如“那左边第一个呢？”、“中间那块呢？”
    if (hasNewSpatial && !hasExplicitAttr && /(呢|看下|看看|瞅下)[？?。！!]?$/.test(normalized)) {
      var coreSpatial = normalized
        .replace(/^(那|那么|还有|再看下?|再看看|帮我看下?|看看|请问)[，,、\s]*/, "")
        .replace(/(呢|吧|呀|啊)[？?。！!]*$/, "")
        .trim();
      if (coreSpatial) {
        var hasNoun = /(表|仪|屏|源|板|铭牌|开关|芯片)/.test(coreSpatial);
        var expandedA = coreSpatial + (hasNoun ? "" : prevTarget) + "的" + prevAttr + "是多少？";
        appendLog("cyan", "SmartContext", "多轮语境补全：“" + q + "” → “" + expandedA + "”");
        return expandedA;
      }
    }

    // 情况 B：代词追问同一目标的新属性，例如“它是什么模式？”、“它的单位是什么？”、“是直流还是交流？”
    if (!hasNewSpatial && prevSpatial && /^(它|这个|这块|刚才那个|那它|它的|单位|工作模式|是直流还是交流|直流还是交流)/.test(normalized)) {
      var cleanTail = normalized.replace(/^(那它|它的|它|这个|这块|刚才那个)[的\s]*/, "");
      var expandedB = prevSpatial + prevTarget + "的" + cleanTail;
      appendLog("cyan", "SmartContext", "多轮指代消解：“" + q + "” → “" + expandedB + "”");
      return expandedB;
    }

    return normalized;
  }

  /**
   * 全局自然语言系统操控执行器：听懂“切到人机协同 / 预算调到5KB / 换第二张图 / 放大切片 / 再说一遍 / 重置”直接动手执行并语音回应！
   */
  async function tryExecuteVoiceSystemCommand(rawText, fromVoice) {
    var raw = String(rawText || "").trim();
    if (!raw) return false;
    var clean = raw.replace(/[，,。！？!?、~～\s"“”'‘’]/g, "").toLowerCase();

    var speakReply = function (msg) {
      setSubtitle("🎙️ 助手回应：“" + msg + "”");
      toast(msg);
      appendLog("mint", "VoiceAction", msg);
      if (fromVoice || isAiLiveEnabled()) {
        speakInteractivePrompt(msg, null, null);
      }
    };

    // 1) 复述 / 再说一遍（0 字节秒答）
    if (/^(再说一遍|再念一遍|重复一遍|重播|重播一下|重新播报|没听清|刚才说的啥|刚才结果是多少|刚才读数是多少)$/.test(clean)) {
      // A pending upload answer belongs to this gateway session. Browser
      // speech history may instead contain a prompt from another turn.
      if (!agentEnabled && state.remote && !state.archived && state.controlMode === "autonomous") {
        if ($("query-input")) $("query-input").value = "再说一遍";
        await startExplore(null, "repeat");
      } else if (global.VoiceController?.replayLast?.()) {
        toast("🔊 正在为你重播上一条结论（0 B）");
        appendLog("mint", "VoiceAction", "0 字节语音复述上一轮答案");
      } else if (state.lastTurnContext && state.lastTurnContext.spokenScript) {
        speakReply("刚才的巡检结论是：" + state.lastTurnContext.spokenScript);
      } else {
        speakReply("还没有上一轮的巡检结论，你可以直接问我画面里的读数。");
      }
      return true;
    }

    // 若句子明显是在问画面内容（包含电压/读数/多少/哪里等视觉疑问词，且不是调预算指令），绝不误判为系统控制！
    var looksLikeVisualQuestion = /(电压|电流|读数|数值|电能号|占比|电量|度数|型号|芯片|铭牌|开关|端子|表盘|屏幕|在哪里|什么状态)/.test(clean) && !/预算/.test(clean);
    if (looksLikeVisualQuestion) return false;

    // 2) 切换控制模式（Autonomous / Copilot / Manual）
    if (/(切[换到回]?|打开|开启|进入|用|改为|设为).*(人机协同|协同模式|copilot)|^(人机协同|协同模式|开启协同)$/.test(clean)) {
      setControlMode("copilot");
      speakReply("好的，已切换到人机协同模式，每次请求局部高清图之前我都会先征求你的同意。");
      return true;
    }
    if (/(切[换到回]?|打开|开启|进入|用|改为|设为).*(手动模式|人类手动|手动框选)|^(手动模式|人类手动|我自己框选)$/.test(clean)) {
      setControlMode("manual");
      speakReply("好，已切换到手动模式，你可以在右侧舞台直接拉框选择想看清的位置。");
      return true;
    }
    if (/(切[换到回]?|打开|开启|进入|用|改为|设为).*(ai自主|自主模式|自动模式|全自动)|^(ai自主|自主模式|全自动模式)$/.test(clean)) {
      setControlMode("autonomous");
      speakReply("收到，已切回 AI 自主探索模式。");
      return true;
    }

    // 3) 语音调节视觉预算（如“把预算调到 5KB”、“预算改成 20 千字节”、“增加 2KB 预算”）
    var setBudgetMatch = raw.match(/(?:预算|流量)[^0-9]{0,6}(\d{1,2})\s*(?:kb|k|千字节)?/i) || raw.match(/^(\d{1,2})\s*(?:kb|千字节)\s*(?:预算|流量)$/i);
    if (setBudgetMatch && /(预算|流量)/.test(raw) && !/(多少|剩|用了)/.test(raw)) {
      var targetKb = clamp(Number(setBudgetMatch[1]) || 10, 1, state.currentScene && state.currentScene.unverified ? 10 : 50);
      if (state.busy) {
        speakReply("当前正在探索中，等这一轮跑完或说重置后就能修改预算。");
        return true;
      }
      if (state.archived) { speakReply("已揭晓，请先重置再调整预算。"); return true; }
      await loadSceneSession(state.currentScene, targetKb * 1024);
      speakReply("好的，视觉通信预算已调整为 " + targetKb + " 千字节。");
      return true;
    }
    if (/预算/.test(clean) && /(增加|加一点|上调|提高|调大|加预算)/.test(clean)) {
      if (state.busy) { speakReply("当前正在探索中，请稍候再调预算。"); return true; }
      if (state.archived) { speakReply("已揭晓，请先重置再调整预算。"); return true; }
      var stepUp = (raw.match(/(\d{1,2})/) ? Number(raw.match(/(\d{1,2})/)[1]) : 2);
      var maxKbUp = state.currentScene && state.currentScene.unverified ? 10 : 50;
      var nextKbUp = clamp(Math.round((state.budgetBytes || 10240) / 1024) + stepUp, 1, maxKbUp);
      await loadSceneSession(state.currentScene, nextKbUp * 1024);
      speakReply("好的，已上调预算至 " + nextKbUp + " 千字节。");
      return true;
    }
    if (/预算/.test(clean) && /(减少|减一点|下调|降低|调小|省一点)/.test(clean)) {
      if (state.busy) { speakReply("当前正在探索中，请稍候再调预算。"); return true; }
      if (state.archived) { speakReply("已揭晓，请先重置再调整预算。"); return true; }
      var stepDn = (raw.match(/(\d{1,2})/) ? Number(raw.match(/(\d{1,2})/)[1]) : 2);
      var nextKbDn = clamp(Math.round((state.budgetBytes || 10240) / 1024) - stepDn, 1, 50);
      await loadSceneSession(state.currentScene, nextKbDn * 1024);
      speakReply("好的，已将预算收紧到 " + nextKbDn + " 千字节。");
      return true;
    }

    // 4) 语音切换演示场景 / 换图
    if (!/(多少|是什么|读数|状态|哪里)/.test(clean)) {
      var curIdx = Math.max(0, PRESET_SCENES.findIndex(function (s) { return s.id === (state.currentScene && state.currentScene.id); }));
      var targetScene = null;
      if (/^(下一张|下一张图|下一个场景|换一张|换一张图|换个场景)$/.test(clean)) {
        targetScene = PRESET_SCENES[(curIdx + 1) % PRESET_SCENES.length];
      } else if (/^(上一张|上一张图|上一个场景)$/.test(clean)) {
        targetScene = PRESET_SCENES[(curIdx - 1 + PRESET_SCENES.length) % PRESET_SCENES.length];
      } else if (/(换|切|看|打开|进入|载入).*(第[一1]张|第[一1]个场景|电子实验室|实验室场景)/.test(clean)) {
        targetScene = PRESET_SCENES[0];
      } else if (/(换|切|看|打开|进入|载入).*(第[二2]张|第[二2]个场景|单相电能表)/.test(clean)) {
        targetScene = PRESET_SCENES[1];
      } else if (/(换|切|看|打开|进入|载入).*(第[三3]张|第[三3]个场景|电子四能表|四能表场景)/.test(clean)) {
        targetScene = PRESET_SCENES[2];
      } else if (/(换|切|看|打开|进入|载入).*(第[四4]张|第[四4]个场景|户外三表箱|三表箱)/.test(clean)) {
        targetScene = PRESET_SCENES[3];
      }
      if (targetScene) {
        state.runToken++;
        state.busy = false;
        if ($("query-input")) $("query-input").dataset.autoFilled = "1";
        await loadSceneSession(targetScene, state.budgetBytes);
        speakReply("已切换到「" + targetScene.name + "」，你想查看哪里？");
        return true;
      }
    }

    // 5) 语音放大 / 关闭已获取切片、揭晓原图、重置会话
    if (/^(放大切片|放大看看|把切片放大|把刚才那块放大|看大图|局部放大)$/.test(clean)) {
      if (typeof state._openSliceLoupe === "function" && state._openSliceLoupe()) {
        speakReply("已为你无损放大最新回传的高清切片，没有消耗额外字节。");
      } else {
        speakReply("当前还没有已回传的高清切片，我们先探索获取一块吧。");
      }
      return true;
    }
    if (/^(关闭放大|退出放大|缩回去|收起放大|关掉大图)$/.test(clean)) {
      if (typeof state._closeSliceLoupe === "function") state._closeSliceLoupe();
      speakReply("好的，已缩回原位。");
      return true;
    }
    if (/^(揭晓原图|看看原图|显示原图|对比原图)$/.test(clean)) {
      if (state.truthUrl) {
        activeStage.revealGroundTruth(state.truthUrl);
        speakReply("已在右侧舞台淡入完整真实原图。");
      } else {
        speakReply("为严守零原图泄漏红线，原图会在得出本轮结论后为你揭晓。");
      }
      return true;
    }
    if (/^(重置|重置会话|重新开始|清空重来|再来一局)$/.test(clean)) {
      $("btn-reset")?.click();
      speakReply("好的，已重置会话，10 千字节预算账本已归零。");
      return true;
    }

    return false;
  }

  function showCopilotBar(bbox, estBytes, reason, label) {
    // 暂停右侧舞台雷达思考遮罩，让用户清晰看到紫色推荐选区框！
    if ($("wb-stage-thinking")) $("wb-stage-thinking").hidden = true;
    var naturalTarget = describeProposalNaturally(bbox, reason, label);
    activeStage.showRecommendation({ bbox: bbox, estBytes: estBytes, label: naturalTarget });
    var bar = $("copilot-bar");
    if (bar) bar.classList.add("is-open");
    if ($("copilot-reason")) $("copilot-reason").textContent = reason || ("建议放大核验" + naturalTarget);
    if ($("copilot-est")) $("copilot-est").textContent = "预计 ≈ " + fmt(estBytes) + " B";

    return new Promise(function (resolve) {
      state.copilotConfirmResolver = resolve;
      var isThisActive = function () { return state.copilotConfirmResolver === resolve; };
      setInteractiveLivePill("copilot", "speaking", "🔊 AI 询问中 · 无需等播完，随时可直说「确认 / 跳过 / 我来选」");
      setSubtitle("Copilot 协同：准备放大「" + naturalTarget + "」（预计 " + fmt(estBytes) + " B）· 随时可直接开口说「确认 / 跳过 / 我来选」");

      // 老用户免等待抢话：弹窗第 0ms 即同步开启轻量抢话口令监听，AI 还在说话时就能瞬间听懂“确认/跳过/我来选”！
      if (isAiLiveEnabled()) {
        global.VoiceController?.startPreemptListener?.(function (heardText) {
          if (!isThisActive()) return true;
          var parsed = parseCopilotVoiceCommand(heardText);
          if (parsed.action === "confirm" || parsed.action === "skip" || parsed.action === "takeover" || parsed.action === "redirect") {
            tryConsumeInteractiveReply(heardText, null, true);
            return true;
          }
          return false;
        });
      }

      var promptScript = "我准备放大" + naturalTarget + "，大约消耗" + formatBytesForSpeech(estBytes) + "，要看这里吗？";
      speakInteractivePrompt(promptScript, isThisActive, function () {
        global.VoiceController?.stopPreemptListener?.();
        startInteractiveAutoListen("copilot", isThisActive);
      });
    });
  }

  function hideCopilotBar() {
    var bar = $("copilot-bar");
    if (bar) bar.classList.remove("is-open");
    if (activeStage) activeStage.clearRecommendation();
    global.VoiceController?.stopPreemptListener?.();
    if (state.copilotConfirmResolver) {
      var vc = global.VoiceController;
      if (vc && vc.isRecording && vc.isRecording() && vc.isLiveConfirm && vc.isLiveConfirm()) {
        vc.cancelRecording();
      }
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

    if ($("wb-stage-thinking")) $("wb-stage-thinking").hidden = true;
    if (qEl) qEl.textContent = clarifyCfg.question;
    optHost.innerHTML = "";
    state.activeClarifyOptions = (clarifyCfg.options || []).slice();
    state.activeClarifyOptions.forEach(function (optText) {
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

    return new Promise(function (resolve) {
      state.clarifyResolver = resolve;
      var isThisActive = function () { return state.clarifyResolver === resolve; };
      setInteractiveLivePill("clarify", "speaking", "🔊 AI 正在询问澄清…（播完自动开麦）");
      setSubtitle("等待澄清：“" + clarifyCfg.question + "”（播报后可直接语音回答或点击选项）");
      speakInteractivePrompt(clarifyCfg.question, isThisActive, function () {
        startInteractiveAutoListen("clarify", isThisActive);
      });
    });
  }

  function resolveClarify(choiceText) {
    var vc = global.VoiceController;
    if (vc) {
      if (vc.isSpeaking && vc.isSpeaking()) vc.stop();
      if (vc.isRecording && vc.isRecording()) vc.cancelRecording();
    }
    var bar = $("clarify-bar");
    if (bar) bar.classList.remove("is-open");
    state.activeClarifyOptions = null;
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
    state.activeClarifyOptions = null;
    if (state.clarifyResolver) {
      var vc = global.VoiceController;
      if (vc && vc.isRecording && vc.isRecording() && vc.isLiveConfirm && vc.isLiveConfirm()) {
        vc.cancelRecording();
      }
      var r = state.clarifyResolver;
      state.clarifyResolver = null;
      r(null);
    }
  }

  /* --------------------------------------------------------------------------
   * 主探索流程：语音/文本提问 → 意图识别 → 多轮主动视觉请求 / 记忆复用 → 终局播报
   * ------------------------------------------------------------------------ */
  async function startExplore(customTranscriptObj, exploreModeHint, recording) {
    if (state.budgetDebounceTimer) return toast("正在应用预算，请稍候");
    // 1) 若当前正处于 Copilot 推荐确认或主动语音澄清等待阶段，无论 state.busy 是否为 true，语音与文字输入直接实时响应！
    if (state.copilotConfirmResolver || state.clarifyResolver) {
      var liveReply = (customTranscriptObj && customTranscriptObj.text) || (!customTranscriptObj ? $("query-input")?.value?.trim() : "");
      await tryConsumeInteractiveReply(liveReply, recording, !!customTranscriptObj);
      return;
    }

    // 2) 先拦截全局自然语言控制口令（如“切到人机协同”、“把预算调到5KB”、“换第二张图”、“放大切片”、“再说一遍”、“重置”）
    var candidateCmd = (customTranscriptObj && customTranscriptObj.text)
      || (!customTranscriptObj && !exploreModeHint ? $("query-input")?.value?.trim() : "");
    if (candidateCmd && await tryExecuteVoiceSystemCommand(candidateCmd, !!customTranscriptObj)) {
      if (global.VoiceController?.getState?.() === "thinking") {
        global.VoiceController.setState("idle", 0);
      }
      return;
    }

    // 3) 若上一轮刚结束（state.archived === true），不再死板拦截“归档只读”，而是自动续接新会话实现无缝连续追问！
    if (state.archived) {
      if (state.isReplayReadonly) {
        return toast("当前为历史归档回放只读视图，点「重置」或选一张场景卡即可开始实时对话");
      }
      var isVoiceTurn = !!customTranscriptObj;
      var rawFollow = isVoiceTurn
        ? (customTranscriptObj.text || "")
        : ((exploreModeHint === "memory" ? state.currentScene.followup_memory_q : exploreModeHint === "adjacent" ? state.currentScene.followup_adj_q : $("query-input")?.value?.trim()) || state.currentScene.question);
      var enrichedFollow = rawFollow ? enrichConversationalQuery(rawFollow) : "";
      if (enrichedFollow && $("query-input")) {
        $("query-input").value = enrichedFollow;
        $("query-input").dataset.autoFilled = "0";
      }
      if (customTranscriptObj && enrichedFollow) {
        customTranscriptObj = Object.assign({}, customTranscriptObj, { text: enrichedFollow });
      }
      await loadSceneSession(state.currentScene, state.budgetBytes, { preserveQuery: true });
      if (useBackendSession(state.currentScene) && state.remote) {
        await waitForSocketOpen(state.remote, 4500);
      }
    }

    if (useBackendSession(state.currentScene) && state.remote?.readyState !== 1)
      return toast("等待网关连接");
    if (state.busy) {
      toast("当前正在执行探索，请稍候或点击重置");
      return;
    }

    if (!state.sessionId || !state.senderImage) return toast("等待图像载入");
    var token = ++state.runToken;
    state.busy = true;
    let awaitingGateway = false;
    state.startedAt = performance.now();

    try {
      // 若之前已完成一局且不是连续多轮追问，先重置画布切片保留缩略图
      var isFollowup = exploreModeHint === "memory" || exploreModeHint === "adjacent";
      if (!state.remote && !isFollowup && activeStage.getState().slices.length > 0 && state.controlMode !== "manual") {
        activeStage.reset();
        $("answer-banner-host").innerHTML = "";
        $("reveal-host").innerHTML = "";
        state.trace = [];
        syncTelemetryUI();
      }

      var qInput = $("query-input");
      var isFromVoice = !!customTranscriptObj;
      // 关键保护：语音提问回合绝不偷拿输入框里的旧默认文字！
      var rawQText = isFromVoice
        ? String(customTranscriptObj.text || "").trim()
        : ((qInput && qInput.value.trim()) || state.currentScene.question);
      var needCloudAsr = isFromVoice && !rawQText && !!(recording && recording.size > 0 && asrEnabled && useBackendSession(state.currentScene));
      if (isFromVoice && !rawQText && !needCloudAsr) {
        state.busy = false;
        global.VoiceController?.setState?.("idle", 0);
        toast("未听清语音内容，未发送输入框文字，请再说一次");
        return;
      }
      var qText = exploreModeHint === "repeat" ? "再说一遍" :
        (rawQText ? enrichConversationalQuery(rawQText) : "");
      if (qInput && qText) qInput.value = qText;
      if (qText) {
        state.questionText = qText;
        state.dialogue.push({ role: "user", text: qText });
      }

      // 1) 组装并校验标准 VoiceTranscript 契约
      var vt = (customTranscriptObj && customTranscriptObj.type === "VoiceTranscript")
        ? Object.assign({}, customTranscriptObj, { session_id: state.sessionId, text: qText })
        : {
            type: "VoiceTranscript",
            session_id: state.sessionId,
            is_final: true,
            text: qText,
            raw_asr_text: qText,
            confidence: null,
            hotword_corrected: false,
            audio_duration_ms: 0,
            input_source: "text",
            asr_latency_ms: null,
            user_edited: true,
            pointer_hint: state.pointerHint ? [Number(state.pointerHint[0].toFixed(4)), Number(state.pointerHint[1].toFixed(4))] : null
          };

      if (useBackendSession(state.currentScene)) {
        if (state.remote?.readyState !== 1) return toast("等待网关连接");
        $("btn-confirm-reveal").hidden = true;
        var displayQ = qText || "正在云端识别你的语音…";
        setSendingVisual(true, qText ? "已发送提问 · 等待云端视觉大模型响应…" : "正在通过云端识别你的语音…", "“" + displayQ + "”");
        setSubtitle(qText ? ("已发送提问：“" + qText + "” · 云端视觉大模型思考中…") : "正在上传语音并交由云端百炼识别…");
        appendLog("mint", "VoiceInput", (qText ? ("已发送至云端网关：“" + qText + "”") : "已上传语音音频至云端百炼 ASR 识别") + (vt.pointer_hint ? (" · 空间指代 [" + vt.pointer_hint.join(", ") + "]") : ""));
        // 仅在离线无云端自然语音时才使用浏览器轻量接话，避免机械音混入百炼自然女声
        if (!ttsEnabled && isFromVoice && state.controlMode !== "manual" && qText) {
          var spCue = qText.match(/(左上角|右上角|左下角|右下角|最左边|最右边|左边|右边|上方中间|下方中间|中间|第[一二三四1-4][块个台]?)/);
          var quickAck = spCue ? ("收到，我先看下" + spCue[1] + "。") : "收到，正在扫描全局缩略图。";
          global.VoiceController?.playTTS?.({ spokenScript: quickAck, kind: "progress", afterState: "thinking" });
        }
        let audio = {};
        // 仅在浏览器未实时转写出文字（如 Chrome 无 Web Speech）时才上传 WAV 走百炼 ASR，避免已有文字还被二次音频转写报错打断！
        if (needCloudAsr) {
          updateThinkingVisual("正在上传并转写语音音频…");
          try { audio = await recordedWav(recording); }
          catch { setSendingVisual(false); return toast("录音解码失败，请重录或手动发送文字"); }
          if (state.runToken !== token || state.remote?.readyState !== 1) { setSendingVisual(false); return; }
        }
        state.remote.send(JSON.stringify({type:"VoiceInput", text:qText || undefined,
          input_source:vt.input_source || "text",user_edited:vt.user_edited,pointer_hint:vt.pointer_hint,
          transcribe_only:agentEnabled, ...audio}));
        awaitingGateway = true;
        clearPointerHint();
        return;
      }
      state.transcripts.push(vt);
      auditAndShowPacket("VoiceTranscript", vt);
      appendLog("mint", "VoiceTranscript", "提问：“" + vt.text + "”" + (vt.pointer_hint ? (" · 空间指代 [" + vt.pointer_hint.join(", ") + "]") : ""));
      global.VoiceController?.setState?.("thinking", 0);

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
      if (!awaitingGateway && token === state.runToken) state.busy = false;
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
        ttfa_ms: null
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
    if (enc.bytes > target || delta > st.budget.remaining) {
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
      speech_output: { spoken_script: ans, audio_base64: null, ttfa_ms: null },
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
        if (decision === "cancel") return;
        if (decision === "skip") {
          appendLog("violet", "Copilot", "人工跳过候选区「" + sl.label + "」，节省约 " + fmt(plannedMax) + " B");
          continue;
        }
        if (decision === "takeover") {
          setSubtitle("已接管控制权：请在右侧舞台拖拽选区并点击「发送选区请求」，完成后可点「归还 AI 控制权」");
          return;
        }
        if (decision && typeof decision === "object" && decision.action === "redirect") {
          if ($("query-input")) $("query-input").value = decision.newQuery;
          state.questionText = decision.newQuery;
          appendLog("amber", "Copilot", "已按语音新指令调整关注目标：“" + decision.newQuery + "”");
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

      if (enc.bytes > plannedMax || cost > rem) {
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
    if (!finSt.slices.length || sc.unverified || sc.expect_abstain || (rejectedMidway && finSt.slices.length < 2)) {
      var abstainMsg = (!finSt.slices.length || sc.unverified) ? "证据不足，未识别" : sc.expect_abstain
        ? sc.answer_text
        : ("当前预算（" + fmtBytes(state.budgetBytes) + "）仅够获取粗略定位，关键数字区域模糊且剩余 " + fmtBytes(finSt.budget.remaining) + " 不足高清确认。系统严格执行诚实拒答，可上调预算后继续。");
      state.dialogue.push({ role: "assistant", text: abstainMsg });
      await consumeFinalReveal({
        type: "FinalReveal",
        session_id: state.sessionId,
        status: "abstained",
        answer_text: abstainMsg,
        evidence_bbox_norm: null,
        confidence: 0,
        abstained: true,
        speech_output: {
          spoken_script: sc.expect_abstain
            ? "经高清局部核验，画面数字疑似自检测试图案或异常单位，无法可靠确认读数，系统拒绝猜测。"
            : "当前通信预算不足以看清关键读数，系统拒绝猜测，请追加预算后确认。",
          audio_base64: null,
          ttfa_ms: null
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
      confidence: sc.confidence ?? null,
      abstained: false,
      speech_output: {
        spoken_script: spoken,
        audio_base64: null,
        ttfa_ms: null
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
    if (state.archived || !state.sessionId || !state.senderImage) return;
    state.pendingManualReq = { bbox: bbox.slice(), rawReq: reqFromCanvas,
      sessionId:state.sessionId, version:state.imageVersion };
    $("btn-manual-send").disabled = false;
    var lbl = $("manual-bbox-text");
    if (lbl) {
      lbl.textContent = "已选区 [" + bbox.map(function (v) { return v.toFixed(3); }).join(", ") + "] · 点击「发送选区请求」回传高清切片";
    }
  }

  async function sendManualRegionRequest() {
    if (state.remote && state.busy) return;
    if (state.archived || !state.senderImage || !state.sessionId ||
        state.pendingManualReq?.sessionId !== state.sessionId ||
        state.pendingManualReq.version !== state.imageVersion) {
      toast("请先在右侧主动舞台按住鼠标拖拽框选一块区域");
      return;
    }
    if (useBackendSession(state.currentScene) && !state.wsOnline) return;

    var bbox = state.pendingManualReq.bbox;
    var maxBytes = Math.max(256, Number($("manual-maxbytes")?.value || 1800));
    var qHint = Number($("manual-quality")?.value || 75);
    var vMode = $("manual-visual-mode")?.value || "color";
    var rIdx = state.trace.length + 1;

    var req = {
      type: "RegionRequest",
      session_id: state.sessionId,
      round_index: rIdx,
      requester: "manual",
      bbox_norm: bbox,
      max_bytes: maxBytes,
      quality_hint: qHint,
      visual_mode: vMode,
      reason: "人类手动框选感兴趣局部区域 (" + vMode + ")",
      copilot_confirmed: true,
      progress_tts_short: "正在获取手动框选区域"
    };
    auditAndShowPacket("RegionRequest", req);

    if (state.archived) return toast("归档只读");
    if (state.remote) {
      if (state.remote.readyState !== 1) return toast("等待网关连接");
      req.round_index = ++state.remoteRound;
      state.remote.send(JSON.stringify(req));
      state.busy = true;
      $("btn-manual-send").disabled = true;
      $("btn-manual-final").disabled = true;
      return;
    }
    var curSt = activeStage.getState();
    var meta = 16;
    var enc = encodeRoiCrop(state.senderImage, bbox, Math.max(120, maxBytes - meta), qHint, vMode);
    var cost = enc.bytes + meta;

    if (enc.bytes > maxBytes || cost > curSt.budget.remaining) {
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

    if (req.session_id !== state.sessionId) return;
    activeStage.clearPending();
    state.pendingManualReq = null;
    $("btn-manual-send").disabled = true;
    if ($("manual-bbox-text")) $("manual-bbox-text").textContent = "切片已锐化落位！可继续框选其他区域，或提交结论揭晓原图";
  }

  async function submitManualFinalAnswer() {
    if (state.archived || !state.sessionId || state.busy) return;
    var st = activeStage.getState();
    if (!st.slices.length) {
      toast("请至少先手动框选并点击「发送选区请求」获取 1 片高清局部后，再点提交结论并揭晓");
      return;
    }
    var lastBbox = st.slices[st.slices.length - 1].bbox;
    var qIn = $("query-input");
    var userInput = qIn ? qIn.value.trim() : "";
    var isUserEdited = !!(qIn && qIn.dataset.edited === "1" && qIn.dataset.autoFilled !== "1");
    var looksLikeDirectConclusion = isUserEdited && userInput && !/[？?]/.test(userInput) && !/(多少|是什么|哪里|哪块|哪个|如何|怎么)/.test(userInput);

    // 立即提供明确的加载动效与按钮旋转反馈，让用户一眼知道点击已生效！
    var finalBtn = $("btn-manual-final");
    if (finalBtn) {
      finalBtn.disabled = true;
      finalBtn.innerHTML = '<span class="wb-spin" aria-hidden="true"></span>正在核验揭晓…';
    }
    if ($("btn-manual-send")) $("btn-manual-send").disabled = true;

    if (state.remote) {
      if (state.remote.readyState !== 1) {
        if (finalBtn) { finalBtn.disabled = false; finalBtn.textContent = "提交结论并揭晓"; }
        return toast("等待网关连接");
      }
      state.busy = true;
      setSendingVisual(true, "正在核验你手动框选的高清切片并揭晓完整原图…", "0 额外字节复用已回传切片 · 视觉大模型正在读取选区内容");
      setSubtitle("正在识别你框选的高清切片并生成终局三图揭晓…");
      if (looksLikeDirectConclusion) {
        state.remote.send(JSON.stringify({
          type: "RequestReveal",
          status: "answered",
          abstained: false,
          answer_text: "人工核验结论：" + userInput,
          evidence_bbox_norm: lastBbox,
          confidence: null
        }));
        return;
      }
      try {
        var manualQ = isUserEdited && userInput
          ? userInput
          : "请准确识别并读出该选区画面中的关键文字、铭牌标识、开关状态或仪表读数。";
        var verified = await postJSON("/api/sessions/" + encodeURIComponent(state.sessionId) + "/manual/verify", {
          question: manualQ
        });
        if (state.remote?.readyState !== 1) throw new Error("socket closed");
        if (verified && !verified.abstained && verified.answer_text) {
          state.remote.send(JSON.stringify({
            type: "RequestReveal",
            status: "answered",
            abstained: false,
            answer_text: verified.answer_text,
            evidence_bbox_norm: verified.evidence_bbox_norm || lastBbox,
            confidence: verified.confidence ?? null
          }));
        } else {
          state.remote.send(JSON.stringify({
            type: "RequestReveal",
            status: "abstained",
            abstained: true,
            abstention_reason: (verified && verified.abstention_reason) || "框选区域细节不足以确认读数",
            answer_text: (verified && verified.answer_text) || "当前框选区域未能识别出明确读数，建议调整选区后重试。"
          }));
        }
      } catch (err) {
        setSendingVisual(false);
        state.busy = false;
        if (finalBtn) { finalBtn.disabled = false; finalBtn.textContent = "提交结论并揭晓"; }
        toast("核验揭晓请求失败，请重试");
        appendLog("red", "ManualVerify", String(err));
      }
      return;
    }

    if (state.currentScene.unverified) {
      if (finalBtn) { finalBtn.disabled = false; finalBtn.textContent = "提交结论并揭晓"; }
      return toast("离线无可用识别模型，无法核验");
    }
    setSendingVisual(true, "正在生成手动探索结论与终局三图揭晓…", "正在封装视觉账本与解锁完整原图");
    await wait(240);
    var conclusion = (isUserEdited && userInput && userInput !== state.currentScene.question)
      ? ("人工研判结论：" + userInput)
      : ("人工手动探索核验完成：" + state.currentScene.answer_text);
    var gtEnc = encodeWholeBaseline(state.senderImage, 10240);

    await consumeFinalReveal({
      type: "FinalReveal",
      session_id: state.sessionId,
      status: "answered",
      answer_text: conclusion,
      evidence_bbox_norm: lastBbox,
      confidence: null,
      abstained: false,
      speech_output: {
        spoken_script: conclusion + "，本次手动探索共消耗 " + fmtBytes(st.budget.used) + "。",
        audio_base64: null,
        ttfa_ms: null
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
    invalidateImage();
    const replayToken = ++state.runToken;
    state.busy = false;
    state.trace = [];
    state.dialogue = [];
    state.questionText = item.question_text || "";
    state.cacheHits = 0;
    $("answer-banner-host").innerHTML = "";
    $("reveal-host").innerHTML = "";
    state.archived = true;
    state.isReplayReadonly = true;
    state.truthUrl = null;
    state.ttfaMs = null;
    state.transcripts = (item.transcripts || []).slice();
    document.querySelector('[data-followup="repeat"]').hidden = true;
    state.currentScene = {name:item.title || "归档", scene_type:item.scene_type, evidence_label:"归档证据"};
    $("ws-text").textContent = item.simulated || item.final_reveal?.simulated ? "模拟回放 · 只读" : "归档回放 · 只读";
    $("btn-stage-truth").hidden = true;
    const truth = item.final_reveal?.ground_truth_image_base64;
    if (truth) {
      const image = await LP.loadImage("data:image/jpeg;base64," + stripDataUrl(truth));
      if (replayToken !== state.runToken) return;
      state.senderImage = image;
    }
    switchPage("page-demo");
    toast("正在主舞台逐步回放归档会话：" + item.title);

    var matched = PRESET_SCENES.filter(function (s) { return s.image === item.image_src || s.name === item.title; })[0];
    if (item.session_init && item.session_init.thumbnail && item.session_init.thumbnail.data_base64) {
      state.sessionId = item.session_init.session_id || ("sess_" + Date.now());
      syncBudgetControls(item.session_init.budget_bytes || 10240);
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
      state.archived = true;
      state.isReplayReadonly = true;
    } else {
      await loadSceneSession(PRESET_SCENES[0], item.budget_bytes || 10240);
      state.archived = true;
      state.isReplayReadonly = true;
    }

    if (Array.isArray(item.transcripts) && item.transcripts[0]) {
      auditAndShowPacket("VoiceTranscript", item.transcripts[0]);
      if ($("query-input") && item.transcripts[0].text) $("query-input").value = item.transcripts[0].text;
    }

    if (!item.steps || !item.steps.length) {
      if (item.final_reveal) return consumeFinalReveal(item.final_reveal);
      toast("归档缺少可回放的切片和结论");
      return;
    }

    for (var i = 0; i < item.steps.length; i++) {
      if (replayToken !== state.runToken) return;
      var step = item.steps[i];
      var pkt = JSON.parse(JSON.stringify(step.packet || step));
      if (!pkt.cache_hit && pkt.crop && !pkt.crop.data_base64 && state.senderImage && pkt.bbox_norm) {
        var enc = encodeRoiCrop(state.senderImage, pkt.bbox_norm, pkt.crop.encoded_bytes || 1500, 76, "color");
        pkt.crop.data_base64 = enc.b64;
      }
      await consumeRegionPacket(pkt, step.request);
      await wait(420);
    }
    if (replayToken !== state.runToken) return;
    if (item.final_reveal) {
      if (item.simulated) item.final_reveal.simulated = true;
      await consumeFinalReveal(item.final_reveal);
    }
  }

  /* --------------------------------------------------------------------------
   * WebSocket 网关连接（无缝兼容三号位 communication/ 主服务）
   * ------------------------------------------------------------------------ */
  function updateWsBadge() {
    var badge = $("ws-status-badge");
    var txt = $("ws-text");
    if (!badge || !txt) return;
    if (state.archived && !state.remote && state.sessionId) return;
    var canReconnect = location.pathname.startsWith("/app/") && !state.wsOnline && !state.wsConnecting;
    if (state.wsOnline) {
      badge.className = "lp-badge lp-badge--mint";
      txt.textContent = "WS 网关在线";
      badge.title = "云端 WebSocket 网关已连接";
    } else if (state.wsWaking) {
      badge.className = "lp-badge lp-badge--cyan";
      txt.textContent = state.wsWakeAttempt > 1
        ? ("云端重连中 (" + state.wsWakeAttempt + "/5)…")
        : "正在唤醒云端网关…";
      badge.title = "正在等待 Render 云端后端唤醒（首次冷启动约 10–30 秒）";
    } else if (state.wsConnecting) {
      badge.className = "lp-badge lp-badge--cyan";
      txt.textContent = "正在连接网关…";
      badge.title = "正在建立 WebSocket 会话连接";
    } else {
      badge.className = "lp-badge lp-badge--amber" + (canReconnect ? " is-reconnectable" : "");
      txt.textContent = useBackendSession(state.currentScene) ? "网关未连接（点此重连）" : (canReconnect ? "离线仿真（点此连云端）" : "预置模拟 · 本地脚本");
      badge.title = canReconnect ? "点击重新连接云端网关并载入实时视觉模型" : "后端 WebSocket 网关连接状态";
    }
  }

  function wireWsReconnect() {
    var badge = $("ws-status-badge");
    if (!badge || !location.pathname.startsWith("/app/")) return;
    badge.addEventListener("click", async function () {
      if (state.wsOnline || state.wsWaking) return;
      if (autoReconnectTimer) { clearTimeout(autoReconnectTimer); autoReconnectTimer = null; }
      state.wsConnecting = false;
      invalidateUploadedSceneCache(state.currentScene);
      var ok = await detectLiveBackendCapabilities(true);
      if (ok) {
        await loadSceneSession(state.currentScene, state.budgetBytes, { preserveQuery: true });
        var ready = state.remote ? await waitForSocketOpen(state.remote, 5000) : false;
        if (ready) {
          toast("✓ 云端网关已重新连接，实时会话已恢复！");
        }
      }
    });
  }

  function wireGatewayDemo() {
    var button = $("btn-gateway-demo");
    if (!button || !location.pathname.startsWith("/app/")) return;
    button.hidden = false;
    button.addEventListener("click", async function () {
      if (state.busy) return toast("请等待本轮结束");
      button.disabled = true;
      var token = ++state.runToken;
      state.busy = true;
      var ws;
      try {
        var url = new URL("/ws/demo", location.href);
        url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
        ws = new WebSocket(url);
        var item = await new Promise(function (resolve, reject) {
          var timer = setTimeout(function () { reject(new Error("timeout")); }, 15000);
          ws.onopen = function () {
            state.wsOnline = true;
            updateWsBadge();
            ws.send(JSON.stringify({type: "RunDemo"}));
          };
          ws.onmessage = function (ev) {
            clearTimeout(timer);
            try { resolve(JSON.parse(ev.data)); } catch (err) { reject(err); }
          };
          ws.onclose = function () { clearTimeout(timer); reject(new Error("closed")); };
        });
        if (state.runToken !== token) return;
        if (!item.simulated || !item.steps.length || !item.final_reveal) throw new Error("invalid replay");
        appendLog("mint", "Gateway", "真实裁图与扣账 · 模拟视觉识别");
        await replayArchivedSession(item);
      } catch (error) {
        toast("联调失败，请检查本地网关服务");
        appendLog("red", "Gateway", String(error));
      } finally {
        if (ws) ws.close();
        state.wsOnline = state.remote?.readyState === 1;
        updateWsBadge();
        button.disabled = false;
        if (state.runToken === token) state.busy = false;
      }
    });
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
    var finishedLiveRound = state.archived && !state.isReplayReadonly;
    if ((useBackendSession(state.currentScene) && state.remoteMode !== mode && !state.isReplayReadonly) || finishedLiveRound) {
      loadSceneSession(state.currentScene, state.budgetBytes);
    }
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
    if (activeStage) activeStage.setSelectable(mode === "manual" && !state.archived && !!state.sessionId);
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
    $("gallery-count").textContent = GALLERY_ASSETS.length + " 张 · 含模拟素材";
    host.innerHTML = GALLERY_ASSETS.map(function (g, idx) {
      var tagCls = g[2] === "abstain" ? "lp-badge--red" : (g[2] === "reading" ? "lp-badge--amber" : "lp-badge--cyan");
      var tagTxt = g[2] === "abstain" ? "拒答校验" : (g[2] === "reading" ? "读数" : "定位");
      return '<button type="button" class="wb-gallery-item is-loading" data-gidx="' + idx + '">' +
        '<img src="' + esc(g[0]) + '" alt="' + esc(g[1]) + '" loading="lazy" decoding="async" />' +
        '<em class="lp-badge ' + tagCls + '" style="position:absolute;top:6px;right:6px;z-index:2;font-size:9.5px;padding:1px 6px">' + tagTxt + '</em>' +
        '<span style="z-index:2">' + esc(g[1]) + '</span>' +
      '</button>';
    }).join("");

    $$(".wb-gallery-item", host).forEach(function (btn) {
      var imgEl = btn.querySelector("img");
      if (imgEl) {
        var markReady = function () { btn.classList.remove("is-loading"); btn.classList.add("is-loaded"); };
        var decodeThenShow = function () {
          if (typeof imgEl.decode === "function") {
            imgEl.decode().then(markReady, markReady);
          } else {
            markReady();
          }
        };
        if (imgEl.complete && imgEl.naturalWidth > 0) decodeThenShow();
        else {
          imgEl.addEventListener("load", decodeThenShow, { once: true });
          imgEl.addEventListener("error", markReady, { once: true });
        }
      }
      function enterGalleryScene() {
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
      }
      var clickTimer = null;
      btn.addEventListener("click", function () {
        if (clickTimer) {
          clearTimeout(clickTimer);
          clickTimer = null;
          enterGalleryScene();
          return;
        }
        clickTimer = setTimeout(function () {
          clickTimer = null;
          var alreadySelected = btn.classList.contains("is-selected");
          $$(".wb-gallery-item.is-selected", host).forEach(function (el) { el.classList.remove("is-selected"); });
          if (!alreadySelected) {
            btn.classList.add("is-selected");
            toast("已浮起预览：再单击落下，双击进入主舞台");
          } else {
            btn.blur();
            toast("已落下，移开鼠标继续胶片轮播");
          }
        }, 210);
      });
    });
  }

  function createAdhocImageScene(src, title, loadedImg, meta) {
    meta = meta || {};
    var evBox = meta.evidence_bbox || [0.28, 0.30, 0.70, 0.56];
    var isAbstain = meta.category === "abstain";
    return {
      unverified: !meta.category,
      id: "adhoc_" + Date.now(),
      tag: isAbstain ? "ABSTAIN" : "CUSTOM",
      name: title || "自定义巡检画面",
      scene_type: "industrial_custom",
      image: src,
      _customImg: loadedImg || null,
      expect_abstain: isAbstain,
      question: meta.question || "请定位并读取画面中央仪表或铭牌的关键读数。",
      answer_text: meta.answer_text || "识别模型不可用，无法确认答案。",
      spoken_script: (meta.answer_text || "无法确认答案") + "，本次探索共消耗 {used} 视觉流量。",
      followup_memory_q: "这个仪表显示的是直流还是交流？",
      followup_memory_ans: "直接复用已获取的局部高清缓存：显示面板状态已复核，本次消耗 0 字节。",
      followup_adj_q: "查看下方接线或铭牌参数区",
      followup_adj_bbox: [0.22, 0.60, 0.78, 0.86],
      followup_adj_ans: "已增量获取下方铭牌与端子局部画面。",
      confidence: !meta.category ? null : (isAbstain ? 0.28 : 0.91),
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
    var dotDirty = true;
    function wakeDots() { dotDirty = true; }
    resize();
    global.addEventListener("resize", function () { resize(); wakeDots(); }, { passive: true });
    global.addEventListener("scroll", function () {
      dotField.targetScrollY = -(global.scrollY || global.pageYOffset || 0) * 0.22;
      wakeDots();
    }, { passive: true });
    global.addEventListener("pointermove", function (e) {
      dotField.px = e.clientX; dotField.py = e.clientY; dotField.active = true;
      dotField.tx = (e.clientX / Math.max(1, global.innerWidth) - 0.5) * 14;
      dotField.ty = (e.clientY / Math.max(1, global.innerHeight) - 0.5) * 10;
      wakeDots();
    }, { passive: true });
    doc.documentElement.addEventListener("pointerleave", function () { dotField.active = false; dotField.tx = 0; dotField.ty = 0; wakeDots(); });

    function draw() {
      dotField.raf = requestAnimationFrame(draw);
      if (!dotField.enabled || doc.hidden || !dotDirty) return;
      var ctx = dotField.ctx;
      var w = global.innerWidth, h = global.innerHeight;
      ctx.save();
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, cvs.width, cvs.height);
      ctx.restore();
      dotField.ox += (dotField.tx - dotField.ox) * 0.12;
      dotField.scrollY += (dotField.targetScrollY - dotField.scrollY) * 0.16;
      dotField.oy += ((dotField.ty + dotField.scrollY) - dotField.oy) * 0.14;

      var gap = 40;
      var radius = 180;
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
      if (
        Math.abs(dotField.tx - dotField.ox) < 0.08 &&
        Math.abs(dotField.targetScrollY - dotField.scrollY) < 0.08 &&
        Math.abs((dotField.ty + dotField.scrollY) - dotField.oy) < 0.08
      ) {
        dotDirty = false;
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
      var target = ev.target && ev.target.closest ? ev.target.closest(".lp-btn, .wb-scene-card, .wb-kpi-card, .lp-chart-card") : null;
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

  function ensureBenchmarkCharts(customJson, benchOpts) {
    var root = $("benchmark-charts-root");
    if (!root || !Charts) return;
    if (arguments.length) {
      const report = Charts.fromBenchmark(customJson);
      const dashboard = Charts.renderDashboard(root, report, benchOpts);
      state.benchDashboard?.destroy?.();
      state.exampleSelected = false;
      state.benchDashboard = dashboard;
      ["kpi-acc","kpi-bytes","kpi-ttfa","kpi-handsfree"].forEach((id,i) => {
        const kpi = $(id);
        kpi.textContent = dashboard.labels[i][1];
        kpi.previousElementSibling.textContent = dashboard.labels[i][0];
        kpi.nextElementSibling.textContent = report.source;
      });
      return;
    }
    if (!state.benchDashboard) {
      if (!state.exampleSelected) {
        document.querySelectorAll(".wb-kpi-val").forEach(el => el.textContent = "未知");
        document.querySelectorAll(".wb-kpi-sub").forEach(el => el.textContent = "等待导入");
        root.textContent = "请导入评测报告或主动选择示例";
        return;
      }
      root.replaceChildren();
      document.querySelectorAll(".wb-kpi-label").forEach((el,i) => el.textContent =
        ["示例准确率 C / D","示例流量","示例首包延迟","示例免手操率"][i]);
      document.querySelectorAll(".wb-kpi-val").forEach((el,i) => el.textContent = ["84% / 91%","6540 B","420 ms","94%"][i]);
      document.querySelectorAll(".wb-kpi-sub").forEach(el => el.textContent = "模拟示例 · 非实测");
      state.benchDashboard = Charts.renderDashboard(root, null, {
        idPrefix: "wbBenchChart",
        foot: "模拟示例 · 非实测"
      });
    }
  }

  async function fetchSampleReplaysJson() {
    var urls = location.pathname.startsWith("/app/") ? ["/api/replays/sample"] : ["../datasets/sample-replays.json"];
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
    // 顶栏 iOS 风格「⋯」开发/审计浮层菜单
    (function wireTopbarMore() {
      var btn = $("btn-topbar-more");
      var pop = $("wb-topbar-popover");
      if (!btn || !pop) return;
      btn.addEventListener("click", function (ev) {
        ev.stopPropagation();
        var nextOpen = pop.hidden;
        pop.hidden = !nextOpen;
        btn.setAttribute("aria-expanded", String(nextOpen));
      });
      doc.addEventListener("click", function (ev) {
        if (!pop.hidden && !pop.contains(ev.target) && ev.target !== btn) {
          pop.hidden = true;
          btn.setAttribute("aria-expanded", "false");
        }
      });
    })();

    // 3) 三模式切换
    $$("#mode-seg .lp-segment__item").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setControlMode(btn.dataset.mode);
        toast("已切换至 " + btn.textContent);
      });
    });

    // 4) 预算滑块与 5 档预设联动（0ms 实时预览底部预算水条 + 280ms 防抖避免连发请求）
    var slider = $("budget-slider");

    function previewBudgetImmediately(bytes) {
      syncBudgetControls(bytes);
      var usedPreview = Math.min(state.usedBytes || state.thumbBytes || 0, bytes);
      var remPreview = Math.max(0, bytes - usedPreview);
      if (budgetBar) {
        budgetBar.update({
          totalBytes: bytes,
          usedBytes: usedPreview,
          segments: usedPreview ? [{ bytes: usedPreview, at: usedPreview, label: "缩略图" }] : []
        });
      }
      if ($("budget-text")) $("budget-text").textContent = fmt(bytes);
      if ($("remaining-bytes")) $("remaining-bytes").textContent = fmt(remPreview);
    }
    function applyBudgetKb(kb, immediate) {
      var bytes = requestedBudgetBytes(state, kb);
      if (bytes === null) {
        // Range inputs move before the input event, including keyboard changes.
        syncBudgetControls(state.budgetBytes);
        return toast(state.archived ? "归档只读，请先选择新场景" : "探索期间不能更改预算，请先重置会话");
      }
      previewBudgetImmediately(bytes);
      if (state.budgetDebounceTimer) {
        clearTimeout(state.budgetDebounceTimer);
        state.budgetDebounceTimer = null;
      }
      if (immediate) {
        loadSceneSession(state.currentScene, bytes);
      } else {
        state.budgetDebounceTimer = setTimeout(function () {
          state.budgetDebounceTimer = null;
          loadSceneSession(state.currentScene, bytes);
        }, 280);
      }
    }
    slider?.addEventListener("input", function () { applyBudgetKb(slider.value, false); });
    $("btn-budget-dec")?.addEventListener("click", function () {
      var curKb = Math.round((state.budgetBytes || 10240) / 1024);
      applyBudgetKb(Math.max(1, curKb - 1), false);
    });
    $("btn-budget-inc")?.addEventListener("click", function () {
      var maxKb = state.currentScene && state.currentScene.unverified ? 10 : 50;
      var curKb = Math.round((state.budgetBytes || 10240) / 1024);
      applyBudgetKb(Math.min(maxKb, curKb + 1), false);
    });
    $$("#budget-presets .lp-chip").forEach(function (chip) {
      chip.addEventListener("click", function () { applyBudgetKb(chip.dataset.kb, true); });
    });

    // 5) 开始 / 重置 / 侧栏折叠 / 舞台揭晓原图 / 连续追问
    $("btn-confirm-reveal").addEventListener("click", () => {
      if (!state.archived && !state.busy && state.remote?.readyState === 1) {
        state.remote.send(JSON.stringify({type:"RequestReveal"}));
        state.busy = true;
      }
    });
    $("btn-start")?.addEventListener("click", function () { startExplore(null, null); });
    $("btn-reset")?.addEventListener("click", function () {
      state.runToken++;
      state.busy = false;
      global.VoiceController?.bargeIn?.({ silentToListening: true });
      global.VoiceController?.setState?.("idle", 0);
      clearPointerHint();
      loadSceneSession(state.archived ? PRESET_SCENES[0] : state.currentScene, state.budgetBytes);
      toast("已重置会话与 10KB 预算账本");
    });
    $("btn-toggle-inspector")?.addEventListener("click", function () {
      $("wb-workspace")?.classList.toggle("is-wide");
    });
    $("btn-offline-pack")?.addEventListener("click", async function () {
      setStageSwitching(true, "正在加载离线演示包 datasets/sample-replays.json…");
      try {
        var j = await fetchSampleReplaysJson();
        var first = j && j.replays && j.replays[0];
        if (first) {
          appendLog("mint", "OfflinePack", "已一键载入离线兜底包 datasets/sample-replays.json");
          setStageSwitching(false);
          await replayArchivedSession(global.ReplayCard ? global.ReplayCard.normalize(first) : first);
          return;
        }
        setStageSwitching(false);
        await loadSceneSession(PRESET_SCENES[0], 10240);
        startExplore(null, null);
      } catch (_) {
        setStageSwitching(false);
      }
    });
    $("btn-gallery-prev")?.addEventListener("click", function () {
      var g = $("explorer-gallery");
      if (g) g.scrollBy({ left: -520, behavior: "smooth" });
    });
    $("btn-gallery-next")?.addEventListener("click", function () {
      var g = $("explorer-gallery");
      if (g) g.scrollBy({ left: 520, behavior: "smooth" });
    });
    $("btn-gallery-expand")?.addEventListener("click", function (ev) {
      var g = $("explorer-gallery");
      if (!g) return;
      var expanded = g.classList.toggle("is-expanded");
      ev.currentTarget.textContent = expanded ? "收起为胶片" : "展开全部";
      if ($("btn-gallery-prev")) $("btn-gallery-prev").hidden = expanded;
      if ($("btn-gallery-next")) $("btn-gallery-next").hidden = expanded;
    });
    (function initGalleryFilmstrip() {
      var g = $("explorer-gallery");
      if (!g) return;
      var hovered = false;
      var lastTs = 0;
      var scrollPos = 0;
      var reduced = typeof global.matchMedia === "function" && global.matchMedia("(prefers-reduced-motion: reduce)").matches;
      g.addEventListener("pointerenter", function () { hovered = true; });
      g.addEventListener("pointerleave", function () {
        hovered = false;
        scrollPos = g.scrollLeft;
        lastTs = 0;
      });
      g.addEventListener("scroll", function () {
        if (Math.abs(g.scrollLeft - scrollPos) > 2) scrollPos = g.scrollLeft;
      }, { passive: true });
      g.addEventListener("wheel", function (ev) {
        if (g.classList.contains("is-expanded")) return;
        var delta = Math.abs(ev.deltaY) >= Math.abs(ev.deltaX) ? ev.deltaY : ev.deltaX;
        if (delta !== 0 && g.scrollWidth > g.clientWidth) {
          ev.preventDefault();
          scrollPos = clamp(g.scrollLeft + delta * 1.15, 0, g.scrollWidth - g.clientWidth);
          g.scrollLeft = scrollPos;
        }
      }, { passive: false });
      if (!reduced) {
        function stepFilm(ts) {
          requestAnimationFrame(stepFilm);
          var page = $("page-explorer");
          var hasSelected = !!g.querySelector(".wb-gallery-item.is-selected");
          if (hovered || hasSelected || doc.hidden || !page || page.hidden || g.classList.contains("is-expanded")) {
            lastTs = ts;
            return;
          }
          if (!lastTs) { lastTs = ts; scrollPos = g.scrollLeft; return; }
          var dt = Math.min(0.05, (ts - lastTs) / 1000);
          lastTs = ts;
          var maxScroll = g.scrollWidth - g.clientWidth;
          if (maxScroll > 10) {
            scrollPos += 46 * dt;
            if (scrollPos >= maxScroll) scrollPos = 0;
            g.scrollLeft = scrollPos;
          }
        }
        requestAnimationFrame(stepFilm);
      }
    })();
    $("btn-toggle-dots")?.addEventListener("click", function (ev) {
      dotField.enabled = !dotField.enabled;
      ev.currentTarget.classList.toggle("is-active", dotField.enabled);
      if (!dotField.enabled && dotField.ctx && dotField.canvas) {
        dotField.ctx.clearRect(0, 0, global.innerWidth, global.innerHeight);
      }
    });
    $("btn-stage-truth")?.addEventListener("click", function () {
      if (state.truthUrl) {
        activeStage.revealGroundTruth(state.truthUrl);
        toast("已在右侧舞台淡入完整原图（点击重置可回到渐进拼图）");
      }
    });
    $$("[data-followup]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        if (state.isReplayReadonly) return toast("当前为历史归档回放，请先点重置或选择场景卡");
        var kind = btn.dataset.followup;
        if (!activeStage.getState().slices.length && !state.lastTurnContext) {
          toast("请先点击「开始探索」完成首轮巡检，再体验多轮视觉记忆追问");
          return;
        }
        if (kind === "repeat") {
          tryExecuteVoiceSystemCommand("再说一遍", true);
          return;
        }
        if (state.archived) return toast("已揭晓，原会话只读。发送新问题可开启下一轮。");
        var q = kind === "memory" ? state.currentScene.followup_memory_q
          : state.currentScene.followup_adj_q;
        if ($("query-input") && q) $("query-input").value = q;
        startExplore(null, kind);
      });
    });

    // 6) Copilot 决策按钮 & AI Live 实时收听胶囊 & Manual 参数控件
    $("btn-copilot-confirm")?.addEventListener("click", function () {
      resolveCopilotChoice("confirm");
    });
    $("btn-copilot-skip")?.addEventListener("click", function () {
      resolveCopilotChoice("skip");
    });
    $("btn-copilot-takeover")?.addEventListener("click", function () {
      activateCopilotTakeover(false);
      resolveCopilotChoice("takeover");
    });
    $("copilot-live-pill")?.addEventListener("click", function () {
      if (state.copilotConfirmResolver) {
        setInteractiveLivePill("copilot", "listening", "🎙️ AI Live 聆听中 · 请说「确认」「跳过」或「我来选」");
        global.VoiceController?.startRecording?.({ autoLive: true });
      }
    });
    $("clarify-live-pill")?.addEventListener("click", function () {
      if (state.clarifyResolver) {
        setInteractiveLivePill("clarify", "listening", "🎙️ AI Live 聆听中 · 请直接说出你要查看的目标");
        global.VoiceController?.startRecording?.({ autoLive: true });
      }
    });
    $("copilot-ailive-toggle")?.addEventListener("change", function (ev) {
      if (ev.target.checked && state.copilotConfirmResolver) {
        startInteractiveAutoListen("copilot", function () { return !!state.copilotConfirmResolver; });
      } else if (!ev.target.checked && global.VoiceController?.isRecording?.() && global.VoiceController?.isLiveConfirm?.()) {
        global.VoiceController.cancelRecording();
        setInteractiveLivePill("copilot", "idle", "已暂停自动开麦 · 可点击按钮或点此手动说话");
      }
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

    // 已获取高清切片放大审阅（0 额外字节 · 单击已变清切片或点「放大切片」放大，再点或 Esc 缩回原位）
    var loupeState = { open: false, idx: 0, list: [] };
    function getZoomableSlices() {
      var list = [];
      for (var i = 0; i < state.trace.length; i++) {
        var pkt = state.trace[i] && state.trace[i].packet;
        if (pkt && pkt.accepted && pkt.crop && pkt.crop.data_base64) {
          list.push(pkt);
        }
      }
      return list;
    }
    function renderLoupeIndex(idx) {
      var list = loupeState.list;
      if (!list.length) return;
      loupeState.idx = clamp(idx, 0, list.length - 1);
      var pkt = list[loupeState.idx];
      var fmtName = (pkt.crop && pkt.crop.format) || "jpeg";
      var src = "data:image/" + fmtName + ";base64," + stripDataUrl(pkt.crop.data_base64);
      var imgEl = $("wb-loupe-img");
      if (imgEl) imgEl.src = src;
      var bytes = (pkt.crop.encoded_bytes || 0) + (pkt.crop.meta_bytes || 0);
      if ($("wb-loupe-badge")) $("wb-loupe-badge").textContent = "切片 #" + String(pkt.round_index || (loupeState.idx + 1)).padStart(2, "0") + " · " + fmtBytes(bytes);
      if ($("wb-loupe-meta")) $("wb-loupe-meta").textContent = "第 " + (loupeState.idx + 1) + " / " + list.length + " 片 · 0 额外字节（仅放大已回传像素）";
      if ($("wb-loupe-bbox") && Array.isArray(pkt.bbox_norm)) {
        $("wb-loupe-bbox").textContent = "归一化区域 [" + pkt.bbox_norm.map(function (v) { return Number(v).toFixed(3); }).join(", ") + "]";
      }
      if ($("btn-loupe-prev")) $("btn-loupe-prev").hidden = list.length <= 1;
      if ($("btn-loupe-next")) $("btn-loupe-next").hidden = list.length <= 1;
    }
    function openSliceLoupe(targetIdx) {
      var list = getZoomableSlices();
      if (!list.length) {
        toast("当前还没有已回传的高清切片，请先框选并发送选区请求");
        return false;
      }
      loupeState.list = list;
      loupeState.open = true;
      renderLoupeIndex(typeof targetIdx === "number" ? targetIdx : list.length - 1);
      var ov = $("wb-slice-loupe");
      if (ov) {
        ov.hidden = false;
        requestAnimationFrame(function () { ov.classList.add("is-open"); });
      }
      return true;
    }
    function closeSliceLoupe() {
      var ov = $("wb-slice-loupe");
      if (!ov || !loupeState.open) return;
      loupeState.open = false;
      ov.classList.remove("is-open");
      setTimeout(function () { if (!loupeState.open) ov.hidden = true; }, 220);
    }
    state._openSliceLoupe = openSliceLoupe;
    state._closeSliceLoupe = closeSliceLoupe;
    $("btn-manual-zoom")?.addEventListener("click", function () { openSliceLoupe(); });
    $("btn-stage-zoom")?.addEventListener("click", function () { openSliceLoupe(); });
    $("btn-loupe-close")?.addEventListener("click", closeSliceLoupe);
    $("wb-loupe-stage")?.addEventListener("click", closeSliceLoupe);
    $("wb-slice-loupe")?.addEventListener("click", function (ev) {
      if (ev.target === $("wb-slice-loupe")) closeSliceLoupe();
    });
    $("btn-loupe-prev")?.addEventListener("click", function () {
      renderLoupeIndex((loupeState.idx - 1 + loupeState.list.length) % loupeState.list.length);
    });
    $("btn-loupe-next")?.addEventListener("click", function () {
      renderLoupeIndex((loupeState.idx + 1) % loupeState.list.length);
    });

    // 7) 跨模态空间指代（pointer_hint）+ Manual/双击点击已变清切片直接放大审阅
    var stageDownPt = null;
    activeStage.root.addEventListener("pointerdown", function (ev) {
      stageDownPt = { x: ev.clientX, y: ev.clientY };
    });
    function hitTestZoomableSlice(nx, ny) {
      var list = getZoomableSlices();
      for (var i = list.length - 1; i >= 0; i--) {
        var b = list[i].bbox_norm;
        if (Array.isArray(b) && nx >= b[0] && nx <= b[2] && ny >= b[1] && ny <= b[3]) {
          return i;
        }
      }
      return -1;
    }
    activeStage.root.addEventListener("click", function (ev) {
      var rect = activeStage.root.getBoundingClientRect();
      if (rect.width < 10 || rect.height < 10) return;
      var moved = stageDownPt ? Math.hypot(ev.clientX - stageDownPt.x, ev.clientY - stageDownPt.y) : 0;
      if (moved > 6) return; // 拖拽框选不触发点击
      var nx = clamp((ev.clientX - rect.left) / rect.width, 0, 1);
      var ny = clamp((ev.clientY - rect.top) / rect.height, 0, 1);

      var hit = hitTestZoomableSlice(nx, ny);
      // 全模式（Autonomous / Copilot / Manual）通用：只要不是正在按麦说话指路，单击已变清的高清切片直接弹出 0 字节放大镜！
      if (hit >= 0 && !global.VoiceController?.isRecording?.()) {
        openSliceLoupe(hit);
        return;
      }
      if (state.controlMode === "manual" || state.copilotTakeover) {
        return;
      }
      if (state.archived || !state.sessionId) return;
      var pt = [nx, ny];
      global.VoiceController?.setPointerHint?.(pt);
      setPointerHintUI(pt);
      appendLog("violet", "PointerHint", "已附加画布空间指代坐标 [" + pt[0].toFixed(3) + ", " + pt[1].toFixed(3) + "]");
    });
    activeStage.root.addEventListener("dblclick", function (ev) {
      var rect = activeStage.root.getBoundingClientRect();
      if (rect.width < 10 || rect.height < 10) return;
      var nx = clamp((ev.clientX - rect.left) / rect.width, 0, 1);
      var ny = clamp((ev.clientY - rect.top) / rect.height, 0, 1);
      var hit = hitTestZoomableSlice(nx, ny);
      if (hit >= 0) openSliceLoupe(hit);
    });
    $("pointer-hint-pill")?.addEventListener("click", clearPointerHint);

    var listenHudTimer = null;
    function updateListenHud(mode, text, ratio) {
      var hud = $("wb-listen-hud");
      var txt = $("wb-listen-hud-text");
      var bar = $("wb-listen-hud-bar");
      if (!hud || !txt) return;
      if (listenHudTimer) { clearTimeout(listenHudTimer); listenHudTimer = null; }
      if (mode === "hidden") {
        hud.classList.remove("is-visible", "is-active", "is-sleeping");
        return;
      }
      txt.textContent = text;
      if (bar && typeof ratio === "number") {
        bar.style.setProperty("--listen-pct", clamp(ratio, 0, 1).toFixed(3));
      }
      hud.classList.remove("is-active", "is-sleeping");
      hud.classList.add("is-visible", mode === "sleep" ? "is-sleeping" : "is-active");
      if (mode === "sleep") {
        listenHudTimer = setTimeout(function () {
          hud.classList.remove("is-visible", "is-sleeping");
        }, 4600);
      }
    }
    $("wb-listen-hud")?.addEventListener("click", function () {
      updateListenHud("hidden", "", 0);
      global.VoiceController?.startRecording?.({ autoLive: !!(state.copilotConfirmResolver || state.clarifyResolver) });
    });

    // 8) 语音控制器绑定（待机唤醒 / 识别直发开关 / PTT / VAD / 快捷键 Space & Esc / Barge-in）
    var vc = global.VoiceController;
    if (vc) {
      vc.setHandlers({
        onListenProgress: function (ratio, hasSpoken, isLiveMode, remSec, forceHide) {
          if (forceHide) {
            updateListenHud("hidden", "", 0);
            return;
          }
          if (hasSpoken) {
            updateListenHud("active", isLiveMode ? "🎙️ 已听到你的口令 · 说完稍停即自动执行" : "🎙️ 正在收听你的提问 · 说完自然停顿即自动发送", ratio);
          } else {
            var secTxt = remSec > 0 ? ("（" + remSec.toFixed(1) + "s 未说话自动退回待机）") : "";
            updateListenHud("active", (isLiveMode ? "🎙️ AI Live 等待口令：请说「确认 / 跳过 / 我来选」" : "🎙️ 正在聆听，请直接开口说话") + secTxt, ratio);
          }
        },
        onSilentTimeout: function (info) {
          if (state.copilotConfirmResolver) {
            setInteractiveLivePill("copilot", "idle", "⏸ 暂未检测到说话 · 点此继续语音确认，或点击右侧按钮");
          } else if (state.clarifyResolver) {
            setInteractiveLivePill("clarify", "idle", "⏸ 暂未检测到说话 · 点此继续语音回答，或点击右侧选项");
          }
          var sleepMsg = info && info.wakeEnabled
            ? "💤 未检测到说话，已退回待机（随时喊「像素」或点此重新开口 · 未发送输入框旧文字）"
            : "⏸ 未检测到说话，麦克风已自动休眠（点此或按麦克风重新说话 · 未发送输入框旧文字）";
          updateListenHud("sleep", sleepMsg, 0);
          setSubtitle(sleepMsg);
        },
        onInterim: function (mergedText, isLiveMode) {
          if (!mergedText) return;
          if (state.copilotConfirmResolver) {
            setInteractiveLivePill("copilot", "listening", "🎙️ 正在听：“" + mergedText + "”…");
          } else if (state.clarifyResolver) {
            setInteractiveLivePill("clarify", "listening", "🎙️ 正在听：“" + mergedText + "”…");
          } else if (isLiveMode) {
            setSubtitle("🎙️ AI Live：“" + mergedText + "”");
          }
        },
        onTranscript: function (tr, reason, recording) {
          updateListenHud("hidden", "", 0);
          // 若当前处于 Copilot 推荐确认或语音澄清等待期，直接进入 AI Live 实时口令消解（不受「识别直发」开关阻塞）
          if (state.copilotConfirmResolver || state.clarifyResolver) {
            tryConsumeInteractiveReply(tr && tr.text ? tr.text : "", recording, true);
            return;
          }
          var hasCloudAudio = !!(recording && recording.size > 0 && asrEnabled && useBackendSession(state.currentScene));
          if ((!tr || !tr.text) && !hasCloudAudio) {
            toast("未捕获到清晰语音，可直接编辑输入框点击「发送提问」");
            return;
          }
          var autoSend = $("asr-autosend-toggle") ? $("asr-autosend-toggle").checked : true;
          if (!autoSend && reason !== "wake_one_shot" && tr && tr.text) {
            if ($("query-input")) {
              $("query-input").value = tr.text;
              $("query-input").focus();
            }
            vc.setState("idle", 0);
            setSubtitle("转写完成，请核对微调上方字幕后按 Enter 或点「发送提问」");
            toast("已填入实时字幕，核对微调后点击发送");
            return;
          }
          startExplore(tr, null, recording);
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
        var isInteractiveWait = !!(state.copilotConfirmResolver || state.clarifyResolver);
        var mode = $("voice-mode-select")?.value || "vad";
        if (mode === "ptt") {
          ev.preventDefault();
          vc.startRecording({ autoLive: isInteractiveWait });
        } else {
          if (vc.isRecording()) vc.finishRecording("vad_click");
          else vc.startRecording({ autoLive: isInteractiveWait });
        }
      });
      micBtn?.addEventListener("pointerup", function () {
        if (($("voice-mode-select")?.value || "vad") === "ptt" && vc.isRecording()) vc.finishRecording("ptt");
      });
      micBtn?.addEventListener("pointerleave", function () {
        if (($("voice-mode-select")?.value || "vad") === "ptt" && vc.isRecording()) vc.finishRecording("ptt");
      });

      $("btn-barge")?.addEventListener("click", function () {
        cancelPendingInteractiveSpeech();
        updateListenHud("hidden", "", 0);
        vc.bargeIn();
        var hadOngoingWork = !!(state.busy || state.copilotConfirmResolver || state.clarifyResolver);
        hideCopilotBar();
        hideClarifyBar();
        setSendingVisual(false);
        if (state.busy) {
          state.runToken++;
          state.busy = false;
        }
        if ($("btn-manual-final")) {
          $("btn-manual-final").disabled = false;
          $("btn-manual-final").textContent = "提交结论并揭晓";
        }
        if (state.remote?.readyState === 1) state.remote.send(JSON.stringify({type:"BargeIn"}));
        toast(hadOngoingWork ? "⚡ 已立即打断当前语音与探索，可随时重新提问" : "⚡ 已切断语音播报（快捷键 Esc）");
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
        if (loupeState.open) {
        if (ev.key === "Escape") { ev.preventDefault(); closeSliceLoupe(); return; }
        if (ev.key === "ArrowLeft" && loupeState.list.length > 1) {
          ev.preventDefault();
          renderLoupeIndex((loupeState.idx - 1 + loupeState.list.length) % loupeState.list.length);
          return;
        }
        if (ev.key === "ArrowRight" && loupeState.list.length > 1) {
          ev.preventDefault();
          renderLoupeIndex((loupeState.idx + 1) % loupeState.list.length);
          return;
        }
      }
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
      if (loupeState.open) {
        if (ev.key === "Escape") { ev.preventDefault(); closeSliceLoupe(); return; }
        if (ev.key === "ArrowLeft" && loupeState.list.length > 1) {
          ev.preventDefault();
          renderLoupeIndex((loupeState.idx - 1 + loupeState.list.length) % loupeState.list.length);
          return;
        }
        if (ev.key === "ArrowRight" && loupeState.list.length > 1) {
          ev.preventDefault();
          renderLoupeIndex((loupeState.idx + 1) % loupeState.list.length);
          return;
        }
      }
      if (ev.key === "Escape") {
        $("btn-barge")?.click();
        return;
      }
      if (ev.code === "Space" && !/INPUT|TEXTAREA|SELECT|BUTTON/.test(doc.activeElement?.tagName || "")) {
        ev.preventDefault();
        if (!ev.repeat) global.VoiceController?.startRecording?.({ autoLive: !!(state.copilotConfirmResolver || state.clarifyResolver) });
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
      fileIn.value = "";
      invalidateImage();
      const token = ++state.runToken;
      var url = URL.createObjectURL(f);
      var img = new Image();
      img.onload = function () {
        if (token !== state.runToken) return;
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
    let importVersion = 0;
    let reports = null;
    let tierReport = null;
    const status = $("bench-status");
    const rerun = $("bench-offline");
    const latest = $("bench-latest");
    const choices = $$("[data-bench]");
    function clearComparison(message) {
      reports = null;
      tierReport = null;
      choices.forEach(button => button.hidden = true);
      status.textContent = message;
    }
    function displayCondition(key) {
      ensureBenchmarkCharts(reports[key], {
        pair: reports,
        activeKey: key,
        tiers: tierReport,
        onSelectCondition: displayCondition
      });
      choices.forEach(button => {
        const selected = button.dataset.bench === key;
        button.classList.toggle("is-active", selected);
        button.setAttribute("aria-pressed", String(selected));
      });
    }
    choices.forEach(button => button.addEventListener("click", () => displayCondition(button.dataset.bench)));
    async function loadProjectReport(offline) {
      const version = ++importVersion;
      rerun.disabled = latest.disabled = true;
      status.textContent = offline ? "本机正在跑 60 题，不调用云端，不覆盖项目报告…" : "正在读取项目报告…";
      try {
        const res = await fetch(offline ? "/api/benchmark/offline" : "/api/benchmark",
          {method:offline ? "POST" : "GET", cache:"no-store"});
        if (!res.ok) throw Error("Benchmark unavailable");
        const data = await res.json();
        if (version !== importVersion) return;
        if (!offline) rerun.hidden = !data.can_run_offline;
        if (!data.reports) {
          status.textContent = "尚未发布项目报告，可导入 JSON 或在本机离线复跑。";
          return;
        }
        for (const button of choices) Charts.fromBenchmark(data.reports[button.dataset.bench]);
        reports = data.reports;
        tierReport = (!offline && data.tiers && Charts.fromBudgetTiers)
          ? (() => { try { return Charts.fromBudgetTiers(data.tiers); } catch { return null; } })()
          : null;
        const active = reports.active;
        const scored = active.scoring === "listed_variants";
        status.textContent = active.questions + " 道文字题 · " + active.sessions + " 个会话 · 非正式 · " +
          (scored ? "在线视觉双对比，按列举答案严格匹配，未答计入分母，标注待复核。" :
                    "离线流程验证，未调用识别模型，不计准确率。") +
          (tierReport ? " 另附 " + tierReport.tiers.length + (tierReport.executionMode === "offline" ? " 档离线流量曲线，不计准确率。" : " 档在线预算曲线。") : " 字节数按每个会话最终用量取中位数。");
        choices.forEach(button => {
          const r = reports[button.dataset.bench];
          const label = button.dataset.bench === "active" ? "主动探索" : "整图压缩";
          button.textContent = label + " · " + r.ledger_charged_bytes.image_bytes.median + " B" +
            (scored ? " · 匹配 " + r.matched + "/" + r.questions + " · 未答 " + r.unanswered : "");
          button.hidden = false;
        });
        displayCondition("active");
      } catch {
        if (version === importVersion) status.textContent = "本次读取或运行失败，当前图表未更新。";
      } finally {
        rerun.disabled = latest.disabled = false;
      }
    }
    if (location.pathname.startsWith("/app/")) {
      latest.addEventListener("click", () => loadProjectReport(false));
      rerun.addEventListener("click", () => loadProjectReport(true));
      loadProjectReport(false);
    } else {
      latest.hidden = true;
      status.textContent = "通过本地网关 /app/ 打开可加载项目报告。";
    }
    var benchIn = $("bench-file-input");
    $("btn-import-bench")?.addEventListener("click", function () { benchIn?.click(); });
    benchIn?.addEventListener("change", function () {
      var f = benchIn.files && benchIn.files[0];
      benchIn.value = "";
      if (!f) return;
      const version = ++importVersion;
      f.text().then(function (txt) {
        if (version !== importVersion) return;
        var parsed = JSON.parse(txt);
        if (parsed && parsed.report_schema === "lastpixel.benchmark.budget_tiers.v0.1" && Charts.fromBudgetTiers) {
          const parsedTiers = Charts.fromBudgetTiers(parsed);
          const pick = parsedTiers.tiers.find(t => t.budgetBytes === 10240) || parsedTiers.tiers[0];
          reports = { active: pick.activeRaw, whole_image: pick.wholeRaw };
          tierReport = parsedTiers;
          choices.forEach(button => {
            const r = reports[button.dataset.bench];
            const label = button.dataset.bench === "active" ? "主动探索" : "整图压缩";
            button.textContent = label + " · " + r.ledger_charged_bytes.image_bytes.median + " B";
            button.hidden = false;
          });
          status.textContent = "当前显示手动导入的 " + parsedTiers.tiers.length + " 档预算报告，点击刷新可返回项目报告。";
          displayCondition("active");
          toast("已导入多档评测数据：" + f.name);
          return;
        }
        ensureBenchmarkCharts(parsed);
        clearComparison("当前显示手动导入报告，点击刷新可返回项目报告。");
        toast("已导入评测数据：" + f.name);
      }).catch(function () { if (version === importVersion) toast("导入失败，请检查 JSON、报告版本和指标"); });
    });
    $("btn-reset-bench")?.addEventListener("click", function () {
      importVersion++;
      clearComparison("模拟示例 · 非实测");
      state.benchDashboard?.destroy?.();
      state.exampleSelected = true;
      state.benchDashboard = null;
      ensureBenchmarkCharts();
      toast("已显示模拟示例 · 非实测");
    });

    // 11) 初始化渲染与指针响应中央凹点阵光场 + 弹簧微交互物理
    (function initBrandTypewriter() {
      var el = doc.querySelector(".lp-brand__name");
      if (!el) return;
      var reduced = typeof global.matchMedia === "function" && global.matchMedia("(prefers-reduced-motion: reduce)").matches;
      if (reduced) return;
      var full = "LastPixel";
      el.textContent = "";
      el.classList.add("is-typing");
      var idx = 0;
      function typeNext() {
        if (idx < full.length) {
          idx++;
          el.textContent = full.slice(0, idx);
          var delay = idx === 4 ? 320 : 185; // Last 与 Pixel 间略作机械停顿
          setTimeout(typeNext, delay);
        } else {
          setTimeout(function () { el.classList.remove("is-typing"); }, 1500);
        }
      }
      setTimeout(typeNext, 260);
    })();
    initFoveaDotBackground();
    initMicroInteractions();
    initSpotlightTour();
    renderExplorerGallery();
    if (location.protocol !== "file:") {
      fetch("./assets/demo-meters/test-cases.json").then(function (r) { return r.json(); })
        .then(function (data) {
          data.cases.forEach(function (c) {
            GALLERY_ASSETS.push(["./assets/demo-meters/" + c.file, "模拟 · " + c.title,
              c.category, c.question, c.expected_answer || "视觉定位演示", c.evidence_bbox_norm]);
          });
          renderExplorerGallery();
        }).catch(function () { toast("扩展示例未加载"); });
    }
    preloadSampleReplays();
    (function initArchiveStore() {
      var box = $("replay-cards-container");
      var RC = global.ReplayCard;
      if (!box || !RC) return;
      var onReplay = function (item) { replayArchivedSession(item); };
      if (RC.restore) RC.restore(box, { onReplay: onReplay });
      var fileIn = $("archive-file-input");
      $("btn-archive-import")?.addEventListener("click", function () { fileIn?.click(); });
      fileIn?.addEventListener("change", function () {
        var f = fileIn.files && fileIn.files[0];
        fileIn.value = "";
        if (!f) return;
        f.text().then(function (txt) {
          var items = RC.parseImported(txt);
          items.forEach(function (it) {
            it._normalized = true;
            RC.renderReplayCard(box, it, { onReplay: onReplay });
            RC.persist(it);
          });
          toast("已导入 " + items.length + " 局回放，点卡片「重放」即可回看");
        }).catch(function () { toast("导入失败：请选择从本系统导出的回放 JSON"); });
      });
      $("btn-archive-export-all")?.addEventListener("click", function () {
        if (!RC.exportAll()) toast("暂无可导出的归档（完成一局探索后会自动保存）");
      });
    })();
    if (slider) slider.style.setProperty("--pct", ((10 - 1) / 49 * 100).toFixed(1) + "%");
    detectLiveBackendCapabilities().then(function () {
      loadSceneSession(PRESET_SCENES[0], 10240);
    });
    global.addEventListener("lp-browser-speech-start", event => {
      appendLog("mint", "Browser", "浏览器播音启动 " + Math.round(event.detail.requestToStartMs) + " ms（非云端首包）");
    });
    wireGatewayDemo();
    wireWsReconnect();
  }

  if (doc.readyState === "loading") doc.addEventListener("DOMContentLoaded", init);
  else init();

  global.LastPixelApp = {
    state: state,
    startExplore: startExplore,
    loadSceneSession: loadSceneSession,
    replayArchivedSession: replayArchivedSession,
    setMode: setControlMode,
    switchPage: switchPage,
    toast: toast
  };
})(typeof window !== "undefined" ? window : this);
