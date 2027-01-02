/**
 * ============================================================================
 * LastPixel · 前端语音采音、VAD、实时转写、TTS 播控与 Barge-in 控制器
 * 归属：一号位专属领地（frontend/voice-controller.js）
 *
 * 与五号位视觉层（LastPixel.VoiceWave / .lp-voice）深度协同：
 *   - 完整驱动六态声波：idle / listening / thinking / speaking / waiting / interrupted
 *   - 实时将 Web Audio AnalyserNode 麦克风电平 (0..1) 注入 VoiceWave.setLevel()
 *   - Barge-in 随时打断触发 VoiceWave.pulse() 红色脉冲 + 0ms 切断 TTS
 *   - 产出的 VoiceTranscript 100% 通过 LastPixel.contracts.validate.voiceTranscript 校验
 * ============================================================================
 */
(function (global) {
  "use strict";

  var doc = global.document;
  function $(id) { return doc ? doc.getElementById(id) : null; }
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }

  /* 工控与电子实验室前端热词轻纠错表（覆盖高频同音字、方言口音与口语说法） */
  var HOTWORD_FIXES = [
    [/右上脚|有上角|右尚角/g, "右上角"],
    [/左上脚|做上角|左尚角/g, "左上角"],
    [/右下脚|有下角/g, "右下角"],
    [/左下脚|做下角/g, "左下角"],
    [/最坐边/g, "最左边"],
    [/最又边/g, "最右边"],
    [/万用标|万能表/g, "万用表"],
    [/示波气|试波器/g, "示波器"],
    [/四农表|寺能表/g, "四能表"],
    [/单向电能表|单箱电能表|单向电表/g, "单相电能表"],
    [/设备名牌|名牌/g, "铭牌"],
    [/千瓦石/g, "千瓦时"],
    [/店能号/g, "电能号"],
    [/读树|独数|读素/g, "读数"],
    [/电鸭|店压/g, "电压"],
    [/电留|店流/g, "电流"],
    [/福特(?=\s|$|电压|读数)/g, "伏特"],
    [/豪安/g, "毫安"],
    [/支流(?=电|模式|输出)/g, "直流"],
    [/交留(?=电|模式|输出)/g, "交流"],
    [/人机协铜|人机鞋同|协同魔式/g, "人机协同"],
    [/手动魔式/g, "手动模式"],
    [/自主魔式/g, "自主模式"]
  ];

  /** 判断当前实时转写是否仍像“没说完的半句话”（自动延长停顿容忍度，防止用户思考顿一下就被抢答截断） */
  function isIncompleteUtterance(txt) {
    var s = String(txt || "").replace(/[，,、\s]+$/g, "").trim();
    if (!s) return false;
    if (/^(帮我|请问|麻烦|我想|能不能|帮忙|看一下|看看|瞅一眼|看眼|那个|这个|把|切换到?|调到?|改成?)$/.test(s)) return true;
    if (s.length <= 10 && /(帮我看|看一下|看看|瞅一眼|请问|左上角|右上角|左下角|右下角|左边|右边|左侧|右侧|中间|最左|最右|第[一二三四1-4][个块台张]?|的|和|以及|那|那个|这块|那块)$/.test(s)) {
      return true;
    }
    return false;
  }

  var STATE_META = {
    idle:        { pill: "IDLE · 就绪",        cls: "lp-badge" },
    listening:   { pill: "LISTENING · 聆听中",  cls: "lp-badge lp-badge--mint" },
    thinking:    { pill: "THINKING · 探索推理", cls: "lp-badge lp-badge--amber" },
    speaking:    { pill: "SPEAKING · 语音播报", cls: "lp-badge lp-badge--amber" },
    waiting:     { pill: "WAITING · 等待澄清",  cls: "lp-badge lp-badge--cyan" },
    interrupted: { pill: "BARGE-IN · 已打断",   cls: "lp-badge lp-badge--red" }
  };

  var stream = null;
  var recorder = null;
  var audioChunks = [];
  var startedAt = 0;
  var asrDoneAt = 0;
  var audioCtx = null;
  var analyser = null;
  var rafId = 0;
  var silenceSince = 0;
  var vadAsrTimer = null;
  var noiseFloor = 0.03;
  var speechDetected = false;
  var currentState = "idle";
  var isSpeaking = false;
  var lastSpokeEndAt = 0;

  var recognition = null;
  var preemptRecognition = null;
  var wakeRecognition = null;
  var wakeEnabled = false;
  var wakeTriggeredFlag = false;
  var lastWakeAt = 0;
  var ttsTimeoutTimer = null;

  var WAKE_REGEX = /(你好像素|嗨像素|像素同学|小像素|像素|last\s*pixel|pixel|皮克索|批克索)/i;
  var BARGE_REGEX = /(停一下|别说了|停止播报|打断|暂停|闭嘴|stop)/i;

  var finalTranscript = "";
  var interimTranscript = "";
  var pointerHint = null;
  var liveConfirmMode = false;

  var lastSpokenScript = "";
  var lastAudioBase64 = null;
  var audioEl = null;
  var waveInstance = null;

  var handlers = {
    onTranscript: null,
    onInterim: null,
    onListenProgress: null,
    onSilentTimeout: null,
    onStateChange: null,
    onUnavailable: null,
    onPointerHintChange: null,
    onWakeTriggered: null
  };

  /** Web Audio 合成轻柔双降音（未说话自动退出收音退回待机时的听觉反馈） */
  function playSleepCue() {
    try {
      var AC = global.AudioContext || global.webkitAudioContext;
      if (!AC) return;
      var ctx = new AC();
      var now = ctx.currentTime;
      var osc = ctx.createOscillator();
      var gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(620, now);
      osc.frequency.exponentialRampToValueAtTime(415, now + 0.16);
      gain.gain.setValueAtTime(0.001, now);
      gain.gain.linearRampToValueAtTime(0.085, now + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0008, now + 0.18);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + 0.18);
      setTimeout(function () { try { ctx.close(); } catch (_) {} }, 260);
    } catch (_) {}
  }

  /** Web Audio 合成轻柔 0.14s 轮流对话提示音（AI Live 播报结束自动开麦时提示用户开口） */
  function playListenCue() {
    try {
      var AC = global.AudioContext || global.webkitAudioContext;
      if (!AC) return;
      var ctx = new AC();
      var now = ctx.currentTime;
      var osc = ctx.createOscillator();
      var gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(587.33, now);
      osc.frequency.exponentialRampToValueAtTime(880, now + 0.11);
      gain.gain.setValueAtTime(0.001, now);
      gain.gain.linearRampToValueAtTime(0.11, now + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0008, now + 0.14);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + 0.14);
      setTimeout(function () { try { ctx.close(); } catch (_) {} }, 220);
    } catch (_) {}
  }

  /** Web Audio 合成清脆 0.2s "Ding!" 唤醒提示音（零外部音频文件依赖） */
  function playWakeDing() {
    try {
      var AC = global.AudioContext || global.webkitAudioContext;
      if (!AC) return;
      var ctx = new AC();
      var now = ctx.currentTime;
      var osc1 = ctx.createOscillator();
      var osc2 = ctx.createOscillator();
      var gain = ctx.createGain();
      osc1.type = "sine";
      osc2.type = "triangle";
      osc1.frequency.setValueAtTime(880, now);
      osc1.frequency.exponentialRampToValueAtTime(1318.5, now + 0.08);
      osc2.frequency.setValueAtTime(1760, now + 0.04);
      gain.gain.setValueAtTime(0.001, now);
      gain.gain.linearRampToValueAtTime(0.22, now + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0008, now + 0.22);
      osc1.connect(gain);
      osc2.connect(gain);
      gain.connect(ctx.destination);
      osc1.start(now);
      osc2.start(now + 0.04);
      osc1.stop(now + 0.22);
      osc2.stop(now + 0.22);
      setTimeout(function () { try { ctx.close(); } catch (_) {} }, 320);
    } catch (_) {}
  }

  /** 启动/停止“像素 / Pixel”待机免手语音唤醒监听（先申请麦克风 + 实时音量监测 + 透明错误诊断） */
  async function setWakeEnabled(flag) {
    wakeEnabled = !!flag;
    if (!wakeEnabled) {
      stopWakeListener();
      stopAnalyser();
      setState("idle", 0);
      updateLiveSubtitle("已关闭待机语音唤醒（仍可点击麦克风或按住 Space 提问）", false);
      return false;
    }

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      wakeEnabled = false;
      notifyDegraded("当前页面环境不支持麦克风访问，请用系统 Edge / Chrome 打开 http://localhost:5500/frontend/");
      return false;
    }
    try {
      if (!stream) {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
        });
      }
    } catch (_) {
      wakeEnabled = false;
      notifyDegraded("麦克风权限被拒或未插麦：请在浏览器地址栏左侧允许麦克风权限");
      return false;
    }

    // 开启待机实时音量监测（声波会随你的声音起伏，一眼确认麦克风有声音输入！）
    setState("waiting", 0.08);
    startWakeLevelMonitor();

    var SR = global.SpeechRecognition || global.webkitSpeechRecognition;
    if (!SR) {
      updateLiveSubtitle("麦克风已连通！当前内置浏览器不含 Web Speech 语音词识别，请用系统 Edge / Chrome 打开，或按住 Space 说话", false);
      return true;
    }

    startWakeListener();
    updateLiveSubtitle("待机唤醒已就绪：直接喊「像素」或「Pixel」即可唤醒（声波会随你说话跳动）", false);
    return true;
  }

  function startWakeLevelMonitor() {
    if (!stream || analyser) return;
    try {
      var AC = global.AudioContext || global.webkitAudioContext;
      if (!AC) return;
      audioCtx = new AC();
      var source = audioCtx.createMediaStreamSource(stream);
      analyser = audioCtx.createAnalyser();
      analyser.fftSize = 512;
      source.connect(analyser);
      var buf = new Uint8Array(analyser.frequencyBinCount);

      var tick = function () {
        if (!analyser || !wakeEnabled) return;
        if (recorder && recorder.state === "recording") {
          rafId = requestAnimationFrame(tick);
          return;
        }
        analyser.getByteTimeDomainData(buf);
        var sum = 0;
        for (var i = 0; i < buf.length; i++) {
          var d = (buf[i] - 128) / 128;
          sum += d * d;
        }
        var vol = clamp(Math.sqrt(sum / buf.length) * 4.5, 0, 1);
        if (!isSpeaking) {
          if (waveInstance) waveInstance.setLevel(vol);
          else global.VoiceWave?.setState?.("waiting", vol);
        }
        rafId = requestAnimationFrame(tick);
      };
      rafId = requestAnimationFrame(tick);
    } catch (_) {}
  }

  function startWakeListener() {
    if (!wakeEnabled || wakeRecognition || (recorder && recorder.state === "recording")) return;
    var SR = global.SpeechRecognition || global.webkitSpeechRecognition;
    if (!SR) return;
    var lastErr = null;
    try {
      wakeRecognition = new SR();
      wakeRecognition.lang = "zh-CN";
      wakeRecognition.interimResults = true;
      wakeRecognition.continuous = true;
      wakeRecognition.onresult = function (ev) {
        var heard = "";
        for (var i = ev.resultIndex; i < ev.results.length; i++) {
          heard += ev.results[i][0].transcript || "";
        }
        var clean = heard.trim();
        if (!clean) return;
        // 屏蔽 TTS 刚播报完 750ms 内的电脑扬声器残余回声，防止把 AI 自己的话当成用户说话
        if (!isSpeaking && performance.now() - lastSpokeEndAt < 750) return;

        // TTS 播报期间：仅命中唤醒词或明确打断词才触发 Barge-in，绝不把外放声音写入字幕栏
        if (isSpeaking) {
          if (WAKE_REGEX.test(clean) || BARGE_REGEX.test(clean)) {
            triggerWakeWord(clean, true);
          }
          return;
        }
        // 待机监听期间实时在字幕栏反馈听到的词
        if (!global.LastPixelApp?.state?.busy) {
          updateLiveSubtitle("待机监听中（喊「像素」或「Pixel」唤醒）· 听到：“" + clean + "”", false);
        }
        if (WAKE_REGEX.test(clean)) {
          triggerWakeWord(clean, false);
        }
      };
      wakeRecognition.onerror = function (ev) {
        lastErr = ev && ev.error ? ev.error : "unknown";
        if (lastErr === "network") {
          notifyDegraded("麦克风已通，但 Chrome 自带唤醒云服务不可达（network）——请改用 Edge 体验免手唤醒，或直接点左侧麦克风使用百炼云端语音识别！");
        } else if (lastErr === "not-allowed" || lastErr === "service-not-allowed") {
          notifyDegraded("语音识别权限被阻止（" + lastErr + "），请改用系统 Edge / Chrome 打开并允许麦克风");
        }
      };
      wakeRecognition.onend = function () {
        wakeRecognition = null;
        if (wakeEnabled && !(recorder && recorder.state === "recording") && lastErr !== "not-allowed" && lastErr !== "service-not-allowed") {
          setTimeout(startWakeListener, lastErr === "network" ? 2500 : 380);
        }
      };
      wakeRecognition.start();
    } catch (_) {
      wakeRecognition = null;
    }
  }

  function stopWakeListener() {
    if (wakeRecognition) {
      try { wakeRecognition.onend = null; wakeRecognition.stop(); } catch (_) {}
      wakeRecognition = null;
    }
  }

  /** 收到前端或后端唤醒命中信号：播 0.2s Ding! 提示音 + 切 listening 态 + 兼容一句连说提取后半句 */
  function triggerWakeWord(rawHeard, fromBargeIn) {
    var now = performance.now();
    if (now - lastWakeAt < 1200) return;
    lastWakeAt = now;
    wakeTriggeredFlag = true;
    stopWakeListener();

    if (fromBargeIn || isSpeaking) bargeIn({ silentToListening: true });
    playWakeDing();
    if (typeof handlers.onWakeTriggered === "function") handlers.onWakeTriggered(rawHeard);

    // 若用户一句连说（如“小爱同学，右上角第三个表电压多少”或协同下“像素，确认”），自动提取后半句直接进入执行！
    var remainder = String(rawHeard || "").replace(WAKE_REGEX, "").replace(/^[，,。！？!\s]+/, "").trim();
    if (remainder.length >= 4 || /^(确认|确定|好的|好|可以|行|同意|跳过|不要|不用|算了|手动|我来|接管|是|对|否|ok|yes|no|skip)$/i.test(remainder)) {
      updateLiveSubtitle("唤醒成功（Ding!）· 已捕获指令：“" + remainder + "”", !liveConfirmMode);
      setState("thinking", 0);
      var tr = buildTranscript({ overrideText: remainder, wakeTriggered: true, liveConfirm: true });
      if (typeof handlers.onTranscript === "function") handlers.onTranscript(tr, "wake_one_shot", null);
      if (wakeEnabled) setTimeout(startWakeListener, 1200);
      return;
    }

    updateLiveSubtitle("唤醒成功（Ding!）· 请说出你的巡检问题…", false);
    startRecording({ wakeTriggered: true });
  }

  function applyHotwords(raw) {
    var out = String(raw || "");
    var changed = false;
    for (var i = 0; i < HOTWORD_FIXES.length; i++) {
      var next = out.replace(HOTWORD_FIXES[i][0], HOTWORD_FIXES[i][1]);
      if (next !== out) { out = next; changed = true; }
    }
    return { text: out, corrected: changed };
  }

  function attachWave(inst) {
    waveInstance = inst || null;
    if (waveInstance) waveInstance.setState(currentState);
  }

  function setState(st, level) {
    var next = STATE_META[st] ? st : "idle";
    currentState = next;
    var lv = (level != null && isFinite(Number(level))) ? clamp(Number(level), 0, 1) : 0;

    if (waveInstance) {
      if (next === "interrupted") waveInstance.pulse();
      else {
        waveInstance.setState(next);
        waveInstance.setLevel(lv);
      }
    } else if (global.VoiceWave) {
      if (next === "interrupted" && typeof global.VoiceWave.pulse === "function") global.VoiceWave.pulse();
      else if (typeof global.VoiceWave.setState === "function") global.VoiceWave.setState(next, lv);
    }

    var dockEl = $("wb-voice-bar");
    if (dockEl) dockEl.dataset.state = next;

    var stateEl = $("voice-state-text");
    if (stateEl) {
      stateEl.textContent = STATE_META[next].pill;
      stateEl.className = "wb-voice-pill " + STATE_META[next].cls;
    }

    if (typeof handlers.onStateChange === "function") {
      handlers.onStateChange(next, lv);
    }
  }

  function updateLiveSubtitle(text, syncInput) {
    var sub = $("live-subtitle");
    if (sub && text != null) sub.textContent = text;
    if (syncInput) {
      var inp = $("query-input");
      if (inp) {
        inp.value = text;
        inp.dataset.edited = "0";
      }
    }
  }

  function notifyDegraded(msg) {
    updateLiveSubtitle(msg, false);
    if (typeof handlers.onUnavailable === "function") handlers.onUnavailable(msg);
  }

  function stopAnalyser() {
    if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
    if (audioCtx) {
      try { audioCtx.close(); } catch (_) {}
      audioCtx = null;
      analyser = null;
    }
    if (waveInstance) waveInstance.setLevel(0);
  }

  function clearVadAsrTimer() {
    if (vadAsrTimer) {
      clearTimeout(vadAsrTimer);
      vadAsrTimer = null;
    }
  }

  function startAnalyser() {
    if (!stream) return;
    try {
      var AC = global.AudioContext || global.webkitAudioContext;
      if (!AC) return;
      audioCtx = new AC();
      var source = audioCtx.createMediaStreamSource(stream);
      analyser = audioCtx.createAnalyser();
      analyser.fftSize = 512;
      source.connect(analyser);
      var buf = new Uint8Array(analyser.frequencyBinCount);
      noiseFloor = 0.045;
      speechDetected = false;
      var consecutiveSpeechFrames = 0;

      var tick = function () {
        if (!analyser) return;
        analyser.getByteTimeDomainData(buf);
        var sum = 0;
        for (var i = 0; i < buf.length; i++) {
          var d = (buf[i] - 128) / 128;
          sum += d * d;
        }
        var rms = Math.sqrt(sum / buf.length);
        var vol = clamp(rms * 4.2, 0, 1);

        if (waveInstance) waveInstance.setLevel(vol);
        else global.VoiceWave?.setState?.("listening", vol);

        var elapsedFromStart = performance.now() - startedAt;
        // 前 420ms 为环境底噪校准与提示音消声保护窗：只学习环境底噪，绝不误判为用户开口！
        if (elapsedFromStart < 420) {
          noiseFloor = noiseFloor * 0.78 + vol * 0.22;
          consecutiveSpeechFrames = 0;
          if (typeof handlers.onListenProgress === "function") {
            var warmMax = liveConfirmMode ? 9500 : 5000;
            handlers.onListenProgress(clamp(1 - elapsedFromStart / warmMax, 0, 1), false, liveConfirmMode, Math.max(0, (warmMax - elapsedFromStart) / 1000));
          }
          rafId = requestAnimationFrame(tick);
          return;
        }

        // 自适应跟踪环境底噪，避免笔记本风扇/电流底噪误触发或卡死 VAD
        if (vol < noiseFloor) noiseFloor = noiseFloor * 0.85 + vol * 0.15;
        else if (vol < noiseFloor * 1.45) noiseFloor = noiseFloor * 0.96 + vol * 0.04;

        var silenceGate = Math.max(0.115, Math.min(0.28, noiseFloor * 2.25));
        if (vol > silenceGate * 1.32) {
          consecutiveSpeechFrames++;
          // 必须连续 ≥ 9 帧（约 150ms 持续人声能量）才认定用户真的开口说话，彻底过滤风扇/鼠标点击/瞬态杂音！
          if (consecutiveSpeechFrames >= 9) {
            if (!speechDetected && !(finalTranscript + interimTranscript).trim()) {
              updateLiveSubtitle(
                liveConfirmMode
                  ? "🎙️ 已捕捉到你的语音口令，说完稍停即自动执行…"
                  : "🎙️ 正在收音中…（说完自然停顿约 1 秒即自动识别发送）",
                false
              );
            }
            speechDetected = true;
          }
        } else {
          consecutiveSpeechFrames = Math.max(0, consecutiveSpeechFrames - 2);
        }

        var modeSel = $("voice-mode-select");
        if (liveConfirmMode || !modeSel || modeSel.value === "vad") {
          var t = performance.now();
          var curMerged = (finalTranscript + interimTranscript).trim();
          var holdNormal = (!liveConfirmMode && isIncompleteUtterance(curMerged)) ? 2150 : 1320;
          var speechHoldMs = liveConfirmMode ? 720 : holdNormal;
          var minRunMs = liveConfirmMode ? 520 : 1200;
          var noSpeechMaxMs = liveConfirmMode ? 9500 : 5000;
          if (vol < silenceGate) {
            if (!silenceSince) silenceSince = t;
            var idleElapsed = t - silenceSince;
            if (typeof handlers.onListenProgress === "function") {
              var remRatio = speechDetected
                ? clamp(1 - idleElapsed / speechHoldMs, 0, 1)
                : clamp(1 - (t - startedAt) / noSpeechMaxMs, 0, 1);
              handlers.onListenProgress(remRatio, speechDetected, liveConfirmMode, Math.max(0, (noSpeechMaxMs - (t - startedAt)) / 1000));
            }
            if (
              (speechDetected && idleElapsed > speechHoldMs && t - startedAt > minRunMs) ||
              (!speechDetected && idleElapsed > noSpeechMaxMs && t - startedAt > noSpeechMaxMs)
            ) {
              finishRecording(speechDetected ? (liveConfirmMode ? "copilot_live_vad" : "vad") : "no_speech_timeout");
              return;
            }
          } else {
            silenceSince = 0;
            if (typeof handlers.onListenProgress === "function") {
              handlers.onListenProgress(1, true, liveConfirmMode, 0);
            }
          }
        }
        rafId = requestAnimationFrame(tick);
      };
      rafId = requestAnimationFrame(tick);
    } catch (_) {}
  }

  function startBrowserASR() {
    var SR = global.SpeechRecognition || global.webkitSpeechRecognition;
    if (!SR) return;
    try {
      recognition = new SR();
      recognition.lang = "zh-CN";
      recognition.interimResults = true;
      recognition.continuous = true;
      recognition.onresult = function (ev) {
        interimTranscript = "";
        var gotFinal = false;
        for (var i = ev.resultIndex; i < ev.results.length; i++) {
          var res = ev.results[i];
          if (res.isFinal) {
            finalTranscript += res[0].transcript;
            gotFinal = true;
          } else {
            interimTranscript += res[0].transcript;
          }
        }
        asrDoneAt = performance.now();
        var merged = (finalTranscript + interimTranscript).trim();
        if (merged) {
          speechDetected = true;
          if (typeof handlers.onInterim === "function") {
            handlers.onInterim(merged, liveConfirmMode);
          }
          if (liveConfirmMode) {
            updateLiveSubtitle("🎙️ AI Live 实时语音口令：“" + merged + "”", false);
          } else {
            updateLiveSubtitle("实时转写：“" + merged + "”", false);
            var inp = $("query-input");
            if (inp) {
              inp.value = merged;
              inp.dataset.edited = "0";
            }
          }
          var modeSel = $("voice-mode-select");
          if (liveConfirmMode || !modeSel || modeSel.value === "vad") {
            clearVadAsrTimer();
            var incomplete = !liveConfirmMode && isIncompleteUtterance(merged);
            var settleMs = liveConfirmMode
              ? (gotFinal ? 460 : 820)
              : (incomplete ? 2100 : (gotFinal ? 960 : 1450));
            vadAsrTimer = setTimeout(function () {
              if (recorder && recorder.state === "recording") {
                finishRecording(liveConfirmMode ? "copilot_live" : "vad_asr");
              }
            }, settleMs);
          }
        }
      };
      recognition.onerror = function (ev) {
        if (ev && /not-allowed|service-not-allowed/.test(ev.error || "")) {
          notifyDegraded("浏览器语音识别受限，可直接编辑文本框发送提问");
        }
      };
      recognition.onend = function () {
        if (recorder && recorder.state === "recording") {
          try { recognition.start(); } catch (_) {}
        }
      };
      recognition.start();
    } catch (_) {
      recognition = null;
    }
  }

  var TTS_ACRONYMS = {
    AC:1, DC:1, IC:1, LED:1, LCD:1, OLED:1, USB:1, RS:1, CH:1, SW:1, HV:1, LV:1,
    AUX:1, PCB:1, CPU:1, MCU:1, PWM:1, RMS:1, CV:1, CC:1, OCP:1, OVP:1, VA:1, RPM:1,
    KB:1, MB:1, HZ:1, ID:1, IO:1, IP:1, UI:1, AI:1, GND:1, VCC:1
  };
  var TTS_SHORT_WORDS = {
    ON:1, OFF:1, OUT:1, LOW:1, MAX:1, MIN:1, BUS:1, FAN:1, RUN:1, SET:1, KEY:1, BOX:1, LAB:1
  };
  function humanizeEnglishForSpeech(text) {
    var s = String(text || "");
    if (!s) return s;
    s = s.replace(/([A-Za-z])\s*&\s*([A-Za-z])/g, "$1 and $2")
         .replace(/([A-Za-z0-9])\s*[·•∙⋅]\s*([A-Za-z0-9])/g, "$1, $2");
    return s.replace(/\b[A-Z]{2,}\b/g, function (w) {
      if (TTS_ACRONYMS[w]) return w;
      if (w.length >= 4 || TTS_SHORT_WORDS[w]) return w.charAt(0) + w.slice(1).toLowerCase();
      return w;
    });
  }

  /**
   * 协同播报期“免等待抢话口令监听”：AI 还在说“我准备放大…”时，老用户随时说“确认/跳过/我来选”立刻 0ms 切断播报并执行！
   */
  function startPreemptListener(onCommandFn) {
    stopPreemptListener();
    if (recorder && recorder.state === "recording") return false;
    var SR = global.SpeechRecognition || global.webkitSpeechRecognition;
    if (!SR || typeof onCommandFn !== "function") return false;
    try {
      preemptRecognition = new SR();
      preemptRecognition.lang = "zh-CN";
      preemptRecognition.interimResults = true;
      preemptRecognition.continuous = true;
      preemptRecognition.onresult = function (ev) {
        var heard = "";
        for (var i = ev.resultIndex; i < ev.results.length; i++) {
          heard += ev.results[i][0].transcript || "";
        }
        var hw = applyHotwords(heard.trim());
        if (!hw.text) return;
        if (onCommandFn(hw.text) === true) {
          stopPreemptListener();
          stopSpeech();
        }
      };
      preemptRecognition.onerror = function () {};
      preemptRecognition.onend = function () {
        preemptRecognition = null;
      };
      preemptRecognition.start();
      return true;
    } catch (_) {
      preemptRecognition = null;
      return false;
    }
  }

  function stopPreemptListener() {
    if (preemptRecognition) {
      try { preemptRecognition.onend = null; preemptRecognition.stop(); } catch (_) {}
      preemptRecognition = null;
    }
  }

  function stopBrowserASR() {
    stopPreemptListener();
    clearVadAsrTimer();
    if (recognition) {
      try { recognition.stop(); } catch (_) {}
      recognition = null;
    }
  }

  async function startRecording(opts) {
    opts = opts || {};
    stopWakeListener();
    stopPreemptListener();
    if (isSpeaking) bargeIn({ silentToListening: true });
    if (recorder && recorder.state === "recording") {
      if (opts.autoLive) liveConfirmMode = true;
      return true;
    }
    wakeTriggeredFlag = !!opts.wakeTriggered;
    liveConfirmMode = !!opts.autoLive;

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      liveConfirmMode = false;
      if (!opts.autoLive) {
        notifyDegraded("当前环境不支持麦克风采集，已自动切换为文本输入模式");
        $("query-input")?.focus();
      }
      return false;
    }

    try {
      // 显式开启硬件回声消除 / 降噪 / 自动增益，防止外放 TTS 自触发唤醒
      if (!stream) {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true
          }
        });
      }
    } catch (_) {
      liveConfirmMode = false;
      if (!opts.autoLive) {
        notifyDegraded("未检测到麦克风或权限被拒：已无缝切换至文本输入模式");
        $("query-input")?.focus();
      }
      setState(opts.autoLive ? "waiting" : "idle", 0);
      return false;
    }

    if (liveConfirmMode && opts.playCue !== false) {
      playListenCue();
    }

    audioChunks = [];
    finalTranscript = "";
    interimTranscript = "";
    silenceSince = 0;
    startedAt = performance.now();
    asrDoneAt = startedAt;

    try {
      var mime = (typeof MediaRecorder !== "undefined" && MediaRecorder.isTypeSupported("audio/webm;codecs=opus"))
        ? "audio/webm;codecs=opus"
        : undefined;
      recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      recorder.ondataavailable = function (ev) {
        if (ev.data && ev.data.size > 0) audioChunks.push(ev.data);
      };
      recorder.start(220);
    } catch (_) {
      recorder = null;
    }

    $("btn-mic")?.classList.add("is-recording");
    setState("listening", 0.18);
    if (typeof handlers.onListenProgress === "function") {
      handlers.onListenProgress(1, false, liveConfirmMode, liveConfirmMode ? 9.5 : 5.0);
    }
    startAnalyser();
    startBrowserASR();
    updateLiveSubtitle(
      liveConfirmMode
        ? "🎙️ AI Live 聆听中… 请直接说「确认」「跳过」「手动接管」或改口指路"
        : "正在聆听…（说话同时点击右侧主动舞台可附加空间指代坐标 pointer_hint）",
      false
    );
    return true;
  }

  /**
   * 构造严格符合 docs/INTERFACES.md V0.1 契约的 VoiceTranscript 对象
   * （注意：不在 JSON 主体塞入非标准私有二进制字段，音频 Blob 单独通过 getLastAudioBlob 获取）
   */
  function buildTranscript(opts) {
    opts = opts || {};
    var inp = $("query-input");
    var rawText = (finalTranscript + interimTranscript).trim();
    var uiText = inp ? inp.value.trim() : "";
    var isLive = !!opts.liveConfirm;
    var userEdited = !isLive && !!(opts.userEdited || (inp && inp.dataset.edited === "1"));
    var chosen = opts.overrideText
      ? String(opts.overrideText).trim()
      : (isLive ? rawText : (userEdited ? (uiText || rawText) : rawText));
    var hw = applyHotwords(chosen);
    var sid = opts.sessionId || global.LastPixelApp?.state?.sessionId || "sess_pending";
    var dur = startedAt > 0 ? Math.round(performance.now() - startedAt) : 0;
    var lat = (asrDoneAt > startedAt) ? Math.round(asrDoneAt - startedAt) : null;

    return {
      type: "VoiceTranscript",
      session_id: String(sid),
      is_final: true,
      text: hw.text,
      raw_asr_text: rawText || hw.text,
      input_source: userEdited ? "manual" : rawText ? "browser_asr" : "text",
      confidence: null,
      hotword_corrected: hw.corrected,
      audio_duration_ms: dur,
      asr_latency_ms: rawText && !userEdited ? lat : null,
      user_edited: userEdited,
      pointer_hint: pointerHint ? [Number(pointerHint[0].toFixed(4)), Number(pointerHint[1].toFixed(4))] : null,
      wake_triggered: !!(opts.wakeTriggered || wakeTriggeredFlag)
    };
  }

  function finishRecording(reason) {
    var wasLive = liveConfirmMode;
    var wasWake = wakeTriggeredFlag;
    var hadRealSpeech = !!(speechDetected || (finalTranscript + interimTranscript).trim());
    liveConfirmMode = false;
    stopBrowserASR();
    stopAnalyser();
    if (recorder && recorder.state !== "inactive") {
      try { recorder.stop(); } catch (_) {}
    }
    $("btn-mic")?.classList.remove("is-recording");
    wakeTriggeredFlag = false;

    // 关键保护：如果用户唤醒或点开麦克风后一直没有说话（!hadRealSpeech），绝不乱发输入框里的旧文字，而是触发休眠动效提醒！
    if (!hadRealSpeech || reason === "no_speech_timeout") {
      playSleepCue();
      setState(wasLive ? "waiting" : (wakeEnabled ? "waiting" : "idle"), 0);
      if (wakeEnabled) {
        startWakeLevelMonitor();
        setTimeout(startWakeListener, 420);
      }
      if (typeof handlers.onSilentTimeout === "function") {
        handlers.onSilentTimeout({ wasWake: wasWake, wasLive: wasLive, wakeEnabled: wakeEnabled });
      }
      return null;
    }

    var tr = buildTranscript({ liveConfirm: true });
    var blob = getLastAudioBlob();
    if (tr.text || (blob && blob.size > 0)) {
      setState("thinking", 0);
    } else {
      setState(wasLive ? "waiting" : "idle", 0);
    }
    if (typeof handlers.onTranscript === "function") {
      handlers.onTranscript(tr, wasLive ? "copilot_live" : (reason || "manual"), blob);
    }
    if (wakeEnabled) setTimeout(startWakeListener, 1600);
    return tr;
  }

  function cancelRecording() {
    liveConfirmMode = false;
    stopBrowserASR();
    stopAnalyser();
    if (recorder && recorder.state !== "inactive") {
      try { recorder.stop(); } catch (_) {}
    }
    $("btn-mic")?.classList.remove("is-recording");
    if (typeof handlers.onListenProgress === "function") {
      handlers.onListenProgress(0, false, false, 0, true);
    }
    setState("idle", 0);
  }

  function getLastAudioBlob() {
    if (!audioChunks.length) return null;
    return new Blob(audioChunks, { type: "audio/webm" });
  }

  var speechGeneration = 0;
  function stopSpeech() {
    speechGeneration++;
    if (isSpeaking) lastSpokeEndAt = performance.now();
    isSpeaking = false;
    if (ttsTimeoutTimer) { clearTimeout(ttsTimeoutTimer); ttsTimeoutTimer = null; }
    if (audioEl) {
      try {
        audioEl.onplay = audioEl.onended = audioEl.onerror = null;
        audioEl.pause();
        audioEl.currentTime = 0;
      } catch (_) {}
      audioEl = null;
    }
    if ("speechSynthesis" in global) {
      try { global.speechSynthesis.cancel(); } catch (_) {}
    }
  }

  function speakWithBrowserTTS(text, nextStateAfter, onEnd) {
    var afterState = nextStateAfter || "idle";
    if (!text || !("speechSynthesis" in global)) {
      isSpeaking = false;
      setState(afterState, 0);
      if (typeof onEnd === "function") setTimeout(function () { onEnd(false); }, 0);
      return false;
    }
    stopSpeech();
    isSpeaking = true;
    var utter = new SpeechSynthesisUtterance(humanizeEnglishForSpeech(text));
    utter.lang = "zh-CN";
    utter.rate = 1.04;
    const generation = speechGeneration;
    const requestedAt = performance.now();
    var done = false;
    function finishBrowserUtter(ok) {
      if (done || generation !== speechGeneration) return;
      done = true;
      isSpeaking = false;
      lastSpokeEndAt = performance.now();
      setState(afterState, 0);
      if (typeof onEnd === "function") onEnd(ok);
    }
    var guardMs = Math.max(3600, Math.min(14000, text.length * 360));
    ttsTimeoutTimer = setTimeout(function () { finishBrowserUtter(true); }, guardMs);
    utter.onstart = function () {
      if (generation !== speechGeneration) return;
      global.dispatchEvent(new CustomEvent("lp-browser-speech-start", {
        detail: {requestToStartMs: performance.now() - requestedAt}
      }));
      setState("speaking", 0.65);
    };
    utter.onend = function () { finishBrowserUtter(true); };
    utter.onerror = function () { finishBrowserUtter(false); };
    try {
      global.speechSynthesis.speak(utter);
      return true;
    } catch (_) {
      finishBrowserUtter(false);
      return false;
    }
  }

  /**
   * 播放分层 TTS（progress 轻量提示 / clarify 主动澄清 / final 最终结论）
   * 支持 opts.onEnd 回调：播报自然结束后无缝衔接到 AI Live 自动开麦聆听
   */
  function playTTS(opts) {
    opts = opts || {};
    var script = String(opts.spokenScript || opts.text || "").trim();
    var b64 = opts.audioBase64 || opts.audio_base64 || null;
    var kind = opts.kind || "final"; // 'progress' | 'clarify' | 'final'
    var afterState = kind === "clarify" ? "waiting" : (opts.afterState || "idle");
    var onEnd = typeof opts.onEnd === "function" ? opts.onEnd : null;

    if (kind === "final" && script) {
      lastSpokenScript = script;
      lastAudioBase64 = b64;
      var replayBtn = $("btn-replay-tts");
      if (replayBtn) replayBtn.disabled = false;
    }

    var ttsMode = $("tts-mode-select")?.value || "full";
    if (ttsMode === "mute") {
      if (kind === "clarify") setState("waiting", 0);
      if (onEnd) setTimeout(function () { onEnd(true); }, 60);
      return false;
    }
    if (ttsMode === "final_only" && kind === "progress") {
      if (onEnd) setTimeout(function () { onEnd(false); }, 0);
      return false;
    }
    if (!script && !b64) {
      if (onEnd) setTimeout(function () { onEnd(false); }, 0);
      return false;
    }

    stopSpeech();
    if (b64) {
      try {
        var settled = false;
        const generation = speechGeneration;
        audioEl = new Audio("data:audio/mp3;base64," + b64);
        isSpeaking = true;
        // 云端 TTS 音频流 2.5s 超时自动回退浏览器原生 SpeechSynthesis
        ttsTimeoutTimer = setTimeout(function () {
          if (!settled && generation === speechGeneration) {
            settled = true;
            speakWithBrowserTTS(script, afterState, onEnd);
          }
        }, 2500);
        audioEl.onplay = function () {
          if (generation !== speechGeneration) return;
          settled = true;
          if (ttsTimeoutTimer) { clearTimeout(ttsTimeoutTimer); ttsTimeoutTimer = null; }
          setState("speaking", 0.72);
        };
        audioEl.onended = function () {
          if (generation !== speechGeneration) return;
          isSpeaking = false;
          lastSpokeEndAt = performance.now();
          setState(afterState, 0);
          if (onEnd) onEnd(true);
        };
        audioEl.onerror = function () {
          if (!settled && generation === speechGeneration) { settled = true; speakWithBrowserTTS(script, afterState, onEnd); }
        };
        audioEl.play().catch(function () {
          if (!settled && generation === speechGeneration) { settled = true; speakWithBrowserTTS(script, afterState, onEnd); }
        });
        return true;
      } catch (_) {}
    }
    return speakWithBrowserTTS(script, afterState, onEnd);
  }

  /**
   * Barge-in 随时打断：立刻切断当前 TTS 播放，并触发五号位声波红色爆闪脉冲
   */
  function bargeIn(opts) {
    opts = opts || {};
    var wasActive = isSpeaking || (recorder && recorder.state === "recording");
    stopSpeech();
    if (recorder && recorder.state === "recording" && !opts.silentToListening) {
      cancelRecording();
    }
    if (opts.silentToListening) {
      if (waveInstance) waveInstance.pulse();
      return;
    }
    setState("interrupted", 1);
    if (wasActive) {
      updateLiveSubtitle("已触发 Barge-in 随时打断：TTS 播报已立即终止", false);
    }
    setTimeout(function () {
      if (currentState === "interrupted") setState("idle", 0);
    }, 460);
  }

  function setPointerHint(pt) {
    if (Array.isArray(pt) && pt.length >= 2 && isFinite(pt[0]) && isFinite(pt[1])) {
      pointerHint = [clamp(Number(pt[0]), 0, 1), clamp(Number(pt[1]), 0, 1)];
    } else {
      pointerHint = null;
    }
    if (typeof handlers.onPointerHintChange === "function") {
      handlers.onPointerHintChange(pointerHint);
    }
    return pointerHint;
  }

  global.VoiceController = {
    attachWave: attachWave,
    setState: setState,
    getState: function () { return currentState; },
    setWakeEnabled: setWakeEnabled,
    isWakeEnabled: function () { return wakeEnabled; },
    triggerWakeWord: triggerWakeWord,
    playWakeDing: playWakeDing,
    playListenCue: playListenCue,
    startPreemptListener: startPreemptListener,
    stopPreemptListener: stopPreemptListener,
    hasActiveMic: function () { return !!stream; },
    isLiveConfirm: function () { return liveConfirmMode; },
    startRecording: startRecording,
    finishRecording: finishRecording,
    cancelRecording: cancelRecording,
    bargeIn: bargeIn,
    playTTS: playTTS,
    speak: playTTS,
    stop: stopSpeech,
    replayLast: function () {
      if (!lastSpokenScript && !lastAudioBase64) return false;
      return playTTS({ spokenScript: lastSpokenScript, audioBase64: lastAudioBase64, kind: "final" });
    },
    isRecording: function () { return !!(recorder && recorder.state === "recording"); },
    isSpeaking: function () { return isSpeaking; },
    lastScript: function () { return lastSpokenScript; },
    setPointerHint: setPointerHint,
    getPointerHint: function () { return pointerHint; },
    getLastAudioBlob: getLastAudioBlob,
    buildTranscript: buildTranscript,
    setHandlers: function (h) {
      h = h || {};
      if (h.onTranscript) handlers.onTranscript = h.onTranscript;
      if (h.onInterim) handlers.onInterim = h.onInterim;
      if (h.onListenProgress) handlers.onListenProgress = h.onListenProgress;
      if (h.onSilentTimeout) handlers.onSilentTimeout = h.onSilentTimeout;
      if (h.onStateChange) handlers.onStateChange = h.onStateChange;
      if (h.onUnavailable) handlers.onUnavailable = h.onUnavailable;
      if (h.onPointerHintChange) handlers.onPointerHintChange = h.onPointerHintChange;
      if (h.onWakeTriggered) handlers.onWakeTriggered = h.onWakeTriggered;
    }
  };
})(typeof window !== "undefined" ? window : this);
