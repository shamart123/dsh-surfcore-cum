/* 春风·伴侣 M3 界面：只通过版本化 WS 协议与本地服务通信，不直接碰硬件。 */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  function resizeChatInput() {
    const el = $("chatInput");
    if (!el || el.tagName !== "TEXTAREA") return;
    if (!el.value) {
      el.style.height = "";
      el.style.overflowY = "hidden";
      return;
    }
    const computed = getComputedStyle(el);
    const maxHeight = parseFloat(computed.maxHeight) || 160;
    el.style.height = "auto";
    const needed = el.scrollHeight;
    el.style.height = `${Math.min(needed, maxHeight)}px`;
    el.style.overflowY = needed > maxHeight + 1 ? "auto" : "hidden";
  }
  const state = {
    ws: null,
    online: false,
    connectionClosed: false,
    snapshot: null,
    device: null,
    deviceIssue: null,
    foundDevices: [],
    caps: { max_level: 20, max_command_ms: 3000, min_interval_ms: 700, watchdog_ms: 2000 },
    messages: new Map(),
    messageNodes: new Map(),
    messageRenderFrame: 0,
    pendingMessageIds: new Set(),
    raw: [],
    conversations: [],
    activeConversationId: null,
    historyRequestId: 0,
    conversationSwitchBusy: false,
    openModalId: null,
    modalReturnFocus: null,
    sidebarOpen: false,
    reconnectTimer: null,
    pingTimer: null,
    debugTimer: null,
    toastTimer: null,
    idCounter: 0,
    manual: { kind: null, pending: null, keep: null },
    persona: { display_name: "大肥鱼" },
    theme: null,
    portrait: "placeholder",
    voice: { recognition: null, active: false, baseText: "", finalText: "", lastText: "" },
    call: {
      active: false,
      recognition: null,
      restartTimer: null,
      finalBuffer: "",
      speaking: false,
      interruptPromise: null,
    },
    screen: {
      status: "off",
      reason: "",
      summary: "",
      frames: 0,
      localActive: false,
      selecting: false,
      stream: null,
      timer: null,
      busy: false,
      lastSentAt: 0,
      lastSentData: "",
      lastSignature: null,
      crop: null,
      dragStart: null,
    },
    rhythm: {
      timer: null,
      prevGray: null,
      objectUrl: "",
      server: null,
    },
    readiness: {
      modelReady: null,
      modelProvider: "",
      modelDetail: "",
      knownCount: 0,
      share: null,
    },
  };

  const STOP_REASON_TEXT = {
    button: "停止按钮",
    session_cap: "连续使用到点（自动停机）",
    watchdog: "看门狗（硬件归零）",
    device_lost: "设备掉线（硬件归零）",
    system: "系统兜底",
  };
  const WELCOME_KEY = "chunfeng_welcome_v1";
  const KIND_TEXT = { vibration: "震动", suction: "吮吸", rotation: "旋转", linear: "伸缩" };
  const STATE_TEXT = { idle: "idle", connected: "connected", active: "active", stopped: "stopped" };
  const CAP_LABELS = {
    max_level: "强度上限（0–100）",
    max_command_ms: "单条最长（毫秒）",
    min_interval_ms: "命令最小间隔（毫秒）",
    watchdog_ms: "看门狗超时（毫秒）",
  };
  function aiSensitivityLabel(value) {
    const v = Math.max(50, Math.min(200, Math.round(Number(value) / 10) * 10 || 100));
    const tone = v < 100 ? "偏保守" : v > 100 ? "更灵敏" : "标准";
    return `${v}% · ${tone}`;
  }
  const THEME_PRESETS = {
    day: { name: "晨光", bg: "#f7f2ec", accent: "#c85f47", text: "#2d2026" },
    paper: { name: "暖白", bg: "#fbf8f3", accent: "#bf6646", text: "#33262b" },
    mint: { name: "薄荷", bg: "#f0f7f3", accent: "#3e8a6c", text: "#22352c" },
    ocean: { name: "晴空", bg: "#f1f6fb", accent: "#3f70b5", text: "#1f2d3c" },
  };
  const MODEL_PRESETS = {
    deepseek: {
      label: "DeepSeek",
      baseUrls: ["https://api.deepseek.com/v1"],
      models: ["deepseek-chat", "deepseek-reasoner"],
    },
    openai: {
      label: "OpenAI",
      baseUrls: ["https://api.openai.com/v1"],
      models: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"],
    },
    qwen: {
      label: "通义千问（DashScope）",
      baseUrls: ["https://dashscope.aliyuncs.com/compatible-mode/v1"],
      models: ["qwen-plus", "qwen-turbo", "qwen-max", "qwen-long"],
    },
    siliconflow: {
      label: "硅基流动（SiliconFlow）",
      baseUrls: ["https://api.siliconflow.cn/v1"],
      models: ["deepseek-ai/DeepSeek-V3", "deepseek-ai/DeepSeek-R1", "Qwen/Qwen2.5-72B-Instruct"],
    },
    openrouter: {
      label: "OpenRouter",
      baseUrls: ["https://openrouter.ai/api/v1"],
      models: ["deepseek/deepseek-chat", "openai/gpt-4o-mini", "anthropic/claude-3.5-sonnet"],
    },
    ollama: {
      label: "Ollama（本机）",
      baseUrls: ["http://127.0.0.1:11434/v1"],
      models: ["qwen2.5:7b", "llama3.1:8b", "deepseek-r1:8b"],
    },
    lmstudio: {
      label: "LM Studio（本机）",
      baseUrls: ["http://127.0.0.1:1234/v1"],
      models: ["local-model"],
    },
  };
  const SCREEN_VISION_PRESETS = {
    dsh: {
      label: "DSH 当前模型（复用现有大脑）",
      special: true,
      baseUrls: [],
      models: [],
    },
    ollama: {
      label: "Ollama（本机）",
      baseUrls: ["http://127.0.0.1:11434/v1"],
      models: ["qwen2.5vl:7b", "qwen2.5vl:3b", "llava:7b", "llama3.2-vision:11b"],
    },
    lmstudio: {
      label: "LM Studio（本机）",
      baseUrls: ["http://127.0.0.1:1234/v1"],
      models: ["qwen2.5-vl-7b-instruct", "llava-v1.6-mistral-7b"],
    },
    vllm: {
      label: "vLLM（本机）",
      baseUrls: ["http://127.0.0.1:8000/v1"],
      models: ["Qwen/Qwen2.5-VL-7B-Instruct"],
    },
    xinference: {
      label: "Xinference（本机）",
      baseUrls: ["http://127.0.0.1:9997/v1"],
      models: ["qwen2.5-vl-instruct"],
    },
  };
  const SCREEN_PRESET_FIELDS = {
    vision: {
      presets: SCREEN_VISION_PRESETS,
      providerSelect: "setScreenVisionProvider",
      providerKey: "screen.vision_provider",
      urlSelect: "setScreenVisionUrlSelect",
      urlInput: "setScreenVisionUrl",
      urlRow: "setScreenVisionUrlRow",
      urlCustomRow: "setScreenVisionUrlCustomRow",
      modelSelect: "setScreenVisionModelSelect",
      modelInput: "setScreenVisionModel",
      modelRow: "setScreenVisionModelRow",
      modelCustomRow: "setScreenVisionModelCustomRow",
      keyRow: "setScreenVisionKeyRow",
      keyStatus: "screenVisionKeyStatus",
      note: "screenVisionDshNote",
      urlKey: "screen.vision_url",
      modelKey: "screen.vision_model",
    },
  };
  let PORTRAITS = {
    placeholder: { label: "表情占位", file: null, note: "占位立绘 · 随状态切换表情" },
    "deepseek-maid": { label: "DeepSeek 娘原图", file: "deepseek-maid.jpg", note: "绘师 ZipZipPipe · CC BY-NC-SA 4.0（非商用）" },
  };
  let PORTRAIT_ORDER = Object.keys(PORTRAITS);
  const VOICE_HINT_IDLE = "语音转文字：按住「按住说」讲话，松开后转成文字放入输入框，不自动发送；识别由浏览器提供，音频可能发送至浏览器厂商，本软件不保存录音。";

  function nextId(prefix = "c") {
    state.idCounter += 1;
    return `${prefix}-${Date.now().toString(36)}-${state.idCounter.toString(36)}`;
  }

  function fmtTime(ms) {
    const total = Math.max(0, Math.floor(ms / 1000));
    const m = String(Math.floor(total / 60)).padStart(2, "0");
    const s = String(total % 60).padStart(2, "0");
    return `${m}:${s}`;
  }

  function toast(text, kind = "") {
    const el = $("toast");
    el.textContent = text;
    el.className = `toast${kind === "error" ? " error" : ""}`;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.add("hidden"), 2800);
  }

  // 暴露给拆分出的独立模块（web/js/*.js）复用，避免重复实现。
  window.__cf = { $, toast };

  // ------------------------------------------------------------ 主题配色
  function normalizeHex(value, fallback) {
    const m = /^#([0-9a-fA-F]{6})$/.exec(String(value || ""));
    return m ? `#${m[1].toLowerCase()}` : fallback;
  }

  function hexToRgb(hex) {
    const v = normalizeHex(hex, "#000000").slice(1);
    return [parseInt(v.slice(0, 2), 16), parseInt(v.slice(2, 4), 16), parseInt(v.slice(4, 6), 16)];
  }

  function rgbTuple(rgb) {
    return `${Math.round(rgb[0])}, ${Math.round(rgb[1])}, ${Math.round(rgb[2])}`;
  }

  function mixHex(a, b, t) {
    const ca = hexToRgb(a);
    const cb = hexToRgb(b);
    const out = ca.map((v, i) => Math.round(v + (cb[i] - v) * t));
    return `#${out.map((v) => v.toString(16).padStart(2, "0")).join("")}`;
  }

  function relativeLuminance(hex) {
    const [r, g, b] = hexToRgb(hex).map((v) => {
      const s = v / 255;
      return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }

  function contrastRatio(a, b) {
    const la = relativeLuminance(a);
    const lb = relativeLuminance(b);
    const hi = Math.max(la, lb);
    const lo = Math.min(la, lb);
    return (hi + 0.05) / (lo + 0.05);
  }

  function parseSavedTheme(raw) {
    if (raw && typeof raw === "object") return raw;
    if (typeof raw !== "string") return null;
    if (raw.startsWith("{")) {
      try {
        return JSON.parse(raw);
      } catch {
        return null;
      }
    }
    return THEME_PRESETS[raw] ? { preset: raw } : null;
  }

  function normalizeTheme(raw) {
    const saved = parseSavedTheme(raw) || {};
    let key = typeof saved.preset === "string" ? saved.preset : "day";
    if (!THEME_PRESETS[key] && key !== "custom") key = "day";
    const base = THEME_PRESETS[key] || THEME_PRESETS.day;
    return {
      preset: key,
      bg: key === "custom" ? normalizeHex(saved.bg, base.bg) : base.bg,
      accent: key === "custom" ? normalizeHex(saved.accent, base.accent) : base.accent,
      text: key === "custom" ? normalizeHex(saved.text, base.text) : base.text,
    };
  }

  function applyTheme(raw) {
    const theme = normalizeTheme(raw);
    const root = document.documentElement.style;
    const bgRgb = rgbTuple(hexToRgb(theme.bg));
    const accentRgb = rgbTuple(hexToRgb(theme.accent));
    const accentStrong = mixHex(theme.accent, "#ffffff", 0.16);
    const textRgb = rgbTuple(hexToRgb(theme.text));
    const bg1 = mixHex(theme.bg, theme.text, 0.03);
    const bg2 = mixHex(theme.bg, theme.text, 0.06);
    const textSoft = mixHex(theme.text, theme.bg, 0.10);
    const muted = mixHex(theme.text, theme.bg, 0.28);
    root.setProperty("--bg-0", theme.bg);
    root.setProperty("--bg-1", bg1);
    root.setProperty("--bg-2", bg2);
    root.setProperty("--bg-0-rgb", bgRgb);
    root.setProperty("--bg-1-rgb", rgbTuple(hexToRgb(bg1)));
    root.setProperty("--bg-2-rgb", rgbTuple(hexToRgb(bg2)));
    root.setProperty("--text", theme.text);
    root.setProperty("--text-soft", textSoft);
    root.setProperty("--muted", muted);
    root.setProperty("--text-rgb", textRgb);
    root.setProperty("--text-soft-rgb", rgbTuple(hexToRgb(textSoft)));
    root.setProperty("--muted-rgb", rgbTuple(hexToRgb(muted)));
    root.setProperty("--accent", theme.accent);
    root.setProperty("--accent-strong", accentStrong);
    root.setProperty("--accent-rgb", accentRgb);
    root.setProperty("--accent-strong-rgb", rgbTuple(hexToRgb(accentStrong)));
    root.setProperty("--accent-soft", `rgba(${accentRgb}, 0.12)`);
    root.setProperty("--panel", `rgba(${rgbTuple(hexToRgb(bg1))}, 0.90)`);
    root.setProperty("--panel-solid", bg1);
    root.setProperty("--line", `rgba(${textRgb}, 0.14)`);
    root.setProperty("--line-strong", `rgba(${textRgb}, 0.26)`);
    document.documentElement.dataset.theme = theme.preset;
    state.theme = theme;
    const bgInput = $("themeBg");
    const accentInput = $("themeAccent");
    const textInput = $("themeText");
    if (bgInput) bgInput.value = theme.bg;
    if (accentInput) accentInput.value = theme.accent;
    if (textInput) textInput.value = theme.text;
    document.querySelectorAll(".theme-chip").forEach((chip) => {
      chip.classList.toggle("active", chip.dataset.theme === theme.preset);
    });
  }

  function themeError(theme) {
    const textContrast = contrastRatio(theme.text, theme.bg);
    if (textContrast < 4.5) return `文字与背景对比度只有 ${textContrast.toFixed(2)}，至少需要 4.5，未应用。`;
    const accentContrast = contrastRatio(theme.accent, theme.bg);
    if (accentContrast < 3) return `主色与背景对比度只有 ${accentContrast.toFixed(2)}，至少需要 3.0，未应用。`;
    return "";
  }

  async function applyAndSaveTheme(raw) {
    const next = normalizeTheme(raw);
    const error = themeError(next);
    if (error) {
      toast(error, "error");
      applyTheme(state.theme || { preset: "day" });
      return false;
    }
    const previous = state.theme;
    applyTheme(next);
    try {
      const res = await fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ theme: { preset: next.preset, bg: next.bg, accent: next.accent, text: next.text } }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.error || "保存主题失败");
      }
      toast("主题已保存");
      return true;
    } catch (err) {
      applyTheme(previous || { preset: "day" });
      toast(`保存主题失败：${err.message || err}`, "error");
      return false;
    }
  }

  function rawLog(label, obj) {
    state.raw.push(`${new Date().toLocaleTimeString()} ${label} ${JSON.stringify(obj)}`);
    if (state.raw.length > 50) state.raw.splice(0, state.raw.length - 50);
    const pre = $("dbgRaw");
    if (pre && !$("debugModal").classList.contains("hidden")) pre.textContent = state.raw.join("\n");
  }

  function wsSend(type, payload) {
    if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
      toast("本机服务还没连上，稍等一下再试", "error");
      return false;
    }
    const msg = { v: 1, type, id: nextId(), ts: Date.now(), payload };
    state.ws.send(JSON.stringify(msg));
    rawLog("→", msg);
    return true;
  }

  // ------------------------------------------------------------ 连接
  function setOnline(online) {
    state.online = online;
    if (online) state.connectionClosed = false;
    const badge = $("connBadge");
    badge.classList.toggle("online", online);
    badge.classList.toggle("offline", !online);
    badge.querySelector("span").textContent = online ? "本机服务在线" : "本机服务离线";
    if (!online && state.call.active) stopCall({ silent: true, offline: true });
    if (!online) stopManualKeepalive(false);
    applyOfflineControls(!online);
    renderSafetyStrip(state.snapshot);
    renderStoppedControls();
    renderReadiness();
  }

  function applyOfflineControls(offline) {
    document.body.classList.toggle("service-offline", offline);
    for (const id of ["startAiBtn", "startManualBtn", "resumeBtn", "chatResumeBtn", "manualApplyBtn", "stopBtn", "callBtn"]) {
      const el = $(id);
      if (el) el.disabled = offline;
    }
    const send = document.querySelector("#chatForm button[type='submit']");
    if (send) send.disabled = offline;
    if (!offline && state.snapshot && !state.openModalId) renderSnapshot();
  }

  function showPairGate() {
    document.body.classList.add("auth-locked");
    const gate = $("pairGate");
    if (gate) {
      gate.classList.remove("hidden");
      setTimeout(() => {
        const input = $("pairCodeInput");
        if (input) input.focus();
      }, 60);
    }
    stopPing();
    clearTimeout(state.reconnectTimer);
    state.reconnectTimer = null;
    if (state.ws) {
      try {
        state.ws.onclose = null;
        state.ws.close();
      } catch {
        /* 忽略 */
      }
    }
  }

  async function checkAuthAfterClose() {
    try {
      const res = await fetch("/api/auth/status", { cache: "no-store" });
      if (res.ok) {
        const data = await res.json();
        if (data && data.required && !data.authenticated) {
          showPairGate();
          return;
        }
      }
    } catch {
      /* 离线或旧版本服务：继续常规重连 */
    }
    if (document.body.classList.contains("auth-locked")) return;
    state.reconnectTimer = setTimeout(connectWs, 1500);
  }

  async function reconcileState() {
    try {
      const res = await fetch("/api/state", { cache: "no-store" });
      if (res.status === 401) {
        showPairGate();
        return;
      }
      if (!res.ok) return;
      const data = await res.json();
      if (!state.online) return;
      if (data && data.snapshot) state.snapshot = data.snapshot;
      if (data && data.device) state.device = data.device;
      if (data && data.snapshot && data.device) {
        state.snapshot.device = {
          ...(state.snapshot.device || {}),
          connected: Boolean(data.device.connected),
          id: data.device.id || "",
          name: data.device.name || "",
          kinds: data.device.kinds || [],
          outputs: data.device.outputs || {},
          battery: data.device.battery ?? null,
        };
      }
      renderSnapshot();
      renderReadiness();
    } catch {
      /* 由 WebSocket 重连与离线提示兜底 */
    }
  }

  function stopPing() {
    clearInterval(state.pingTimer);
    state.pingTimer = null;
  }

  function startPing() {
    stopPing();
    state.pingTimer = setInterval(() => {
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        const msg = { v: 1, type: "ping", id: nextId("ping"), ts: Date.now(), payload: {} };
        state.ws.send(JSON.stringify(msg));
      }
    }, 1000);
  }

  function connectWs() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws`);
    state.ws = ws;
    ws.onopen = () => {
      setOnline(true);
      startPing();
      reconcileState();
      // 页面刷新/重连后，服务端的连续对话状态以当前页面为准（默认未开启）。
      postDeviceJson("/api/call/mode", { enabled: false });
    };
    ws.onclose = () => {
      state.connectionClosed = true;
      setOnline(false);
      stopPing();
      clearTimeout(state.reconnectTimer);
      checkAuthAfterClose();
    };
    ws.onerror = () => {};
    ws.onmessage = (ev) => {
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }
      handleServerMessage(msg);
    };
  }

  // ------------------------------------------------------------ 服务端消息
  function handleServerMessage(msg) {
    rawLog("←", msg);
    if (!msg || typeof msg !== "object") return;
    if (msg.type === "state.snapshot") {
      state.snapshot = msg.payload;
      if (state.snapshot && state.snapshot.device && !state.device) {
        state.device = {
          connected: Boolean(state.snapshot.device.connected),
          id: state.snapshot.device.id || "",
          name: state.snapshot.device.name || "",
          kinds: state.snapshot.device.kinds || [],
          outputs: state.snapshot.device.outputs || {},
          battery: state.snapshot.device.battery ?? null,
        };
      }
      renderSnapshot();
      return;
    }
    if (msg.type === "screen.state") {
      applyScreenState(msg.payload);
      return;
    }
    if (msg.type === "device.state") {
      const previousKey = state.device ? `${state.device.connected ? 1 : 0}:${state.device.id || ""}` : "";
      state.device = msg.payload;
      if (state.snapshot && state.device) {
        state.snapshot.device = {
          ...(state.snapshot.device || {}),
          connected: Boolean(state.device.connected),
          id: state.device.id || "",
          name: state.device.name || "",
          kinds: state.device.kinds || [],
          outputs: state.device.outputs || {},
          battery: state.device.battery ?? null,
        };
      }
      renderDevice();
      if (state.snapshot) renderManual(state.snapshot);
      const nextKey = state.device ? `${state.device.connected ? 1 : 0}:${state.device.id || ""}` : "";
      if (previousKey !== nextKey) fetchSettings();
      return;
    }
    if (msg.type === "message") {
      const p = msg.payload;
      if (p && p.conversation_id !== undefined && p.conversation_id !== null
        && state.activeConversationId !== null && Number(p.conversation_id) !== Number(state.activeConversationId)) {
        return;
      }
      if (p && p.role === "assistant" && p.streaming) {
        state.call.speaking = !p.final;
      }
      if (p && p.message_id) {
        state.messages.set(p.message_id, p);
        scheduleMessageRender(p.message_id);
      } else {
        renderMessages();
      }
      return;
    }
    if (msg.type === "error") {
      toast(`${msg.payload.message}（${msg.payload.code}）`, "error");
      return;
    }
    if (msg.type === "pong") {
      return;
    }
  }

  // ------------------------------------------------------------ 渲染
  function expressionFor(snapshot) {
    if (!snapshot) return "tsun";
    if (snapshot.state === "active") return snapshot.control_owner === "ai" ? "soft" : "neutral";
    if (snapshot.state === "stopped") return "concerned";
    return "tsun";
  }

  function renderPortrait() {
    const key = Object.prototype.hasOwnProperty.call(PORTRAITS, state.portrait) ? state.portrait : "placeholder";
    const portrait = PORTRAITS[key] || PORTRAITS.placeholder;
    const expression = expressionFor(state.snapshot);
    const target = portrait.url || `/static/assets/portraits/${portrait.file || `${expression}.png`}`;
    const img = $("portrait");
    if (!img) return;
    img.alt = `${state.persona.display_name || "大肥鱼"} · ${portrait.label}`;
    const frame = img.closest(".portrait-frame");
    if (frame) frame.classList.toggle("illustration", Boolean(portrait.file || portrait.url));
    const note = $("portraitNote");
    if (note) note.textContent = portrait.note;
    $("expressionLabel").textContent = (portrait.file || portrait.url) ? portrait.label : expression;
    const deleteBtn = $("portraitDeleteBtn");
    if (deleteBtn) deleteBtn.disabled = key === "placeholder";
    if (img.dataset.target === target) return;
    img.dataset.target = target;
    img.classList.add("switching");
    setTimeout(() => {
      img.src = target;
      img.classList.remove("switching");
    }, 120);
  }

  function applyPortraitList(list) {
    const next = {};
    const order = [];
    for (const item of Array.isArray(list) ? list : []) {
      if (!item || typeof item.id !== "string" || !item.id) continue;
      next[item.id] = {
        label: item.label || item.id,
        file: item.file || null,
        url: item.url || null,
        note: item.note || "",
      };
      order.push(item.id);
    }
    if (!next.placeholder) {
      next.placeholder = { label: "表情占位", file: null, note: "占位立绘 · 随状态切换表情" };
      order.unshift("placeholder");
    }
    PORTRAITS = next;
    PORTRAIT_ORDER = order;
  }

  function renderPortraitSelect(selected) {
    const select = $("portraitSelect");
    if (!select) return "placeholder";
    const value = Object.prototype.hasOwnProperty.call(PORTRAITS, selected) ? selected : "placeholder";
    select.innerHTML = "";
    for (const id of PORTRAIT_ORDER) {
      const item = PORTRAITS[id];
      const option = document.createElement("option");
      option.value = id;
      option.textContent = id === "placeholder" ? "表情占位（随状态切换）" : item.label;
      select.append(option);
    }
    select.value = value;
    return value;
  }

  async function loadPortraits() {
    try {
      const res = await fetch("/api/portraits", { cache: "no-store" });
      if (!res.ok) return false;
      const data = await res.json();
      applyPortraitList(data.portraits || []);
      return true;
    } catch {
      return false;
    }
  }

  async function refreshPortraitList() {
    if (!(await loadPortraits())) return;
    const selected = renderPortraitSelect(state.portrait);
    if (selected !== state.portrait) state.portrait = selected;
    renderPortrait();
  }

  function readFileAsDataUrl(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(reader.error || new Error("读取失败"));
      reader.readAsDataURL(file);
    });
  }

  function controlText(s) {
    if (s.state === "idle") return { text: "未连接设备", cls: "" };
    if (s.state === "connected") return { text: "已连接 · 未启动", cls: "" };
    if (s.state === "active" && s.control_owner === "ai") return { text: "AI 控制中", cls: "ai" };
    if (s.state === "active" && s.control_owner === "manual") return { text: "你手动接管", cls: "manual" };
    if (s.state === "stopped") return { text: "已停止", cls: "stopped" };
    return { text: s.state, cls: "" };
  }

  function isDeviceConnected(snapshot) {
    const dev = state.device || {};
    const snapDev = (snapshot && snapshot.device) || {};
    if (state.device && typeof state.device.connected === "boolean") return state.device.connected;
    return Boolean(snapDev.connected);
  }

  function renderSafetyStrip(snapshot) {
    const dev = state.device || {};
    const snapDev = (snapshot && snapshot.device) || {};
    const connected = isDeviceConnected(snapshot);
    const name = dev.name || snapDev.name || "";
    if (!state.online && state.connectionClosed) {
      $("safetyDeviceText").textContent = "设备：本机服务离线";
    } else {
      $("safetyDeviceText").textContent = connected ? `设备：${name || "已连接"} · 已连接` : "设备：未连接";
    }
    const caps = state.caps || {};
    $("safetyCapsText").textContent =
      `强度上限 ${caps.max_level ?? "—"} · 单条 ${caps.max_command_ms ?? "—"}ms · 最小间隔 ${caps.min_interval_ms ?? "—"}ms`;
    const stop = snapshot && snapshot.stop;
    const stopEl = $("safetyStopText");
    if (!stopEl) return;
    if (stop) {
      stopEl.textContent = `最近停止：${STOP_REASON_TEXT[stop.reason] || stop.reason}`;
      stopEl.classList.remove("hidden");
    } else {
      stopEl.textContent = "";
      stopEl.classList.add("hidden");
    }
  }

  function renderReadiness() {
    const banner = $("readinessBanner");
    if (!banner) return;
    const titleEl = $("readinessTitle");
    const hintEl = $("readinessHint");
    const actionBtn = $("readinessAction");
    const hide = () => {
      banner.classList.add("hidden");
      banner.classList.remove("offline");
    };
    if (!state.online) {
      if (!state.connectionClosed) {
        hide();
        return;
      }
      banner.classList.remove("hidden");
      banner.classList.add("offline");
      titleEl.textContent = "本机服务离线";
      hintEl.textContent = "春风服务还没连上。确认 SurfCore 插件已启动，或回到桌面重新打开春风；恢复后这里会自动更新。";
      actionBtn.textContent = "重新连接";
      actionBtn.dataset.action = "reload";
      return;
    }
    const s = state.snapshot;
    if (!s) {
      hide();
      return;
    }
    const dev = state.device || {};
    const connected = isDeviceConnected(s);
    const compact = window.matchMedia("(max-width: 720px)").matches;
    let title = "";
    let hint = "";
    let action = "";
    let label = "";
    if (state.readiness.modelReady === false) {
      title = "还没有可用的对话模型";
      hint = compact
        ? "在「设置 → 人格与模型」里填 API Key 或本地模型地址。"
        : (state.readiness.modelDetail || "打开「设置 → 人格与模型」填写 API Key 或配置本地模型；配置好之后才能开始对话。");
      action = "open-settings";
      label = "配置模型";
    } else if (!connected) {
      title = "下一步：连接设备";
      hint = compact
        ? (state.readiness.knownCount > 0
          ? "在「设备控制 → 已连接的设备」点上次那台。"
          : "打开设备蓝牙，在「设备控制」点「扫描设备」；或先用 Mock。")
        : (state.readiness.knownCount > 0
          ? "在「设备控制 → 已连接的设备」里直接点上次那台；没有记录就点「扫描设备」。也可以先用 Mock 体验。"
          : "打开设备电源和蓝牙，然后在「设备控制」里点「扫描设备」。也可以先用 Mock 体验，不需要真机。");
      action = "open-drawer";
      label = compact ? "设备控制" : "打开设备控制";
    } else if (s.state === "connected") {
      title = "设备已连接，可以开始了";
      hint = compact
        ? "在「设备控制」里选「开始（AI）」或「开始（手动）」。"
        : "在「设备控制」里选择「开始（AI）」或「开始（手动）」；所有动作都会受当前安全上限约束。";
      action = "open-drawer";
      label = compact ? "去开始" : "选择开始方式";
    }
    if (!title) {
      hide();
      return;
    }
    banner.classList.remove("hidden", "offline");
    titleEl.textContent = title;
    hintEl.textContent = hint;
    actionBtn.textContent = label;
    actionBtn.dataset.action = action;
  }

  function renderStoppedControls() {
    const s = state.snapshot;
    if (!s) return;
    const stateValue = s.state;
    const connected = isDeviceConnected(s);
    const showStopped = stateValue === "stopped" && connected && state.online;
    const notice = $("chatStoppedNotice");
    if (notice) notice.classList.toggle("hidden", !showStopped);
    const chatResume = $("chatResumeBtn");
    if (chatResume) chatResume.classList.toggle("hidden", !showStopped);
    const resumeBtn = $("resumeBtn");
    if (resumeBtn) resumeBtn.classList.toggle("hidden", !showStopped);

    if (stateValue === "stopped") {
      const reasonEl = $("chatStoppedReason");
      if (reasonEl) {
        const reasonText = s.stop ? (STOP_REASON_TEXT[s.stop.reason] || s.stop.reason) : "";
        if (connected) {
          reasonEl.textContent = reasonText ? `停止原因：${reasonText}。` : "继续聊天不会让它动。";
        } else {
          reasonEl.textContent = reasonText
            ? `停止原因：${reasonText}。设备未连接，重新连接后再点「手动恢复」和「开始（AI）」。`
            : "设备未连接，重新连接后再点「手动恢复」和「开始（AI）」。";
        }
      }
    }
    const hints = {
      idle: "设备还没连上。打开「设置 → 设备接入」选择后端并扫描；Mock 可在调试台模拟重连。",
      connected: "设备已连接，尚未启动。选择 AI 或手动开始。",
      active: "运行中。随时可以手动接管，或按停止。",
      stopped: connected
        ? "设备已停止，AI 暂时无法控制设备。先点「手动恢复」，再点「开始（AI）」；也可以继续聊天。"
        : "设备未连接。重新连接设备后，再点「手动恢复」和「开始（AI）」；也可以继续聊天。",
      offline: "本机服务离线。确认 SurfCore 插件已启动，或重新打开春风；恢复后会自动重连。",
    };
    $("sessionHint").textContent = (!state.online && state.connectionClosed) ? hints.offline : (hints[stateValue] || "");
  }

  function renderSnapshot() {
    const s = state.snapshot;
    if (!s) return;
    state.caps = s.caps || state.caps;
    const connected = isDeviceConnected(s);
    const ct = controlText(s);
    const label = $("controlLabel");
    label.textContent = ct.text;
    label.className = `control-label${ct.cls ? " " + ct.cls : ""}`;
    $("stateMini").textContent = STATE_TEXT[s.state] || s.state;
    $("stageLabel").textContent = s.stage || "初起";

    const stateValue = s.state;
    const showStart = stateValue === "connected" && connected;
    $("startAiBtn").classList.toggle("hidden", !showStart);
    $("startManualBtn").classList.toggle("hidden", !showStart);
    $("takeoverBtn").classList.toggle("hidden", !(stateValue === "active" && s.control_owner === "ai"));
    $("returnAiBtn").classList.toggle("hidden", !(stateValue === "active" && s.control_owner === "manual"));

    const stop = s.stop;
    $("stopInfo").textContent = stop
      ? `最近停止：${STOP_REASON_TEXT[stop.reason] || stop.reason} · ${new Date(stop.at).toLocaleTimeString()}`
      : "";

    $("capLevel").textContent = state.caps.max_level;
    $("capMs").textContent = state.caps.max_command_ms;
    $("capInterval").textContent = state.caps.min_interval_ms;
    renderSafetyStrip(s);
    renderStoppedControls();

    renderPortrait();
    renderDevice();
    renderManual(s);
    renderTimer();
    if (s.screen) applyScreenState(s.screen);
  }

  // ------------------------------------------------------------ 屏幕共看
  const SCREEN_STATUS_TEXT = { off: "未开始", watching: "共看中", paused: "已暂停" };
  const SCREEN_MIN_CROP = 0.04;

  function screenCropValid(crop) {
    return !!(crop && crop.w >= SCREEN_MIN_CROP && crop.h >= SCREEN_MIN_CROP);
  }

  function updateScreenCropUI() {
    const box = $("screenCropBox");
    const hint = $("screenCropHint");
    const confirmBtn = $("screenConfirmBtn");
    if (!box || !hint) return;
    const crop = state.screen.crop;
    if (!screenCropValid(crop)) {
      box.classList.add("hidden");
      hint.classList.remove("hidden");
    } else {
      box.classList.remove("hidden");
      hint.classList.add("hidden");
      box.style.left = `${crop.x * 100}%`;
      box.style.top = `${crop.y * 100}%`;
      box.style.width = `${crop.w * 100}%`;
      box.style.height = `${crop.h * 100}%`;
    }
    if (confirmBtn) confirmBtn.disabled = !(state.screen.selecting && screenCropValid(crop));
  }

  function screenCropPoint(ev) {
    const rect = $("screenCropLayer").getBoundingClientRect();
    if (!rect.width || !rect.height) return { x: 0, y: 0 };
    return {
      x: Math.min(1, Math.max(0, (ev.clientX - rect.left) / rect.width)),
      y: Math.min(1, Math.max(0, (ev.clientY - rect.top) / rect.height)),
    };
  }

  function beginScreenCrop(ev) {
    if (!state.screen.stream || !$("screenCropLayer")) return;
    if (ev.button !== undefined && ev.button !== 0) return;
    const point = screenCropPoint(ev);
    state.screen.dragStart = point;
    state.screen.crop = { x: point.x, y: point.y, w: 0, h: 0 };
    try { $("screenCropLayer").setPointerCapture(ev.pointerId); } catch { /* 忽略 */ }
    updateScreenCropUI();
    ev.preventDefault();
  }

  function moveScreenCrop(ev) {
    if (!state.screen.dragStart) return;
    const start = state.screen.dragStart;
    const point = screenCropPoint(ev);
    state.screen.crop = {
      x: Math.min(start.x, point.x),
      y: Math.min(start.y, point.y),
      w: Math.abs(point.x - start.x),
      h: Math.abs(point.y - start.y),
    };
    updateScreenCropUI();
    ev.preventDefault();
  }

  function endScreenCrop(ev) {
    if (!state.screen.dragStart) return;
    state.screen.dragStart = null;
    if (!screenCropValid(state.screen.crop)) {
      state.screen.crop = null;
    } else if (state.screen.localActive) {
      state.screen.lastSentAt = 0;
      state.screen.lastSentData = "";
    state.screen.lastSignature = null;
    }
    try { $("screenCropLayer").releasePointerCapture(ev.pointerId); } catch { /* 忽略 */ }
    updateScreenCropUI();
    ev.preventDefault();
  }

  function applyScreenState(data) {
    if (!data || typeof data !== "object") return;
    const nextStatus = typeof data.status === "string" ? data.status : "off";
    state.screen.status = nextStatus;
    state.screen.reason = typeof data.reason === "string" ? data.reason : "";
    if (typeof data.summary === "string" && data.summary) state.screen.summary = data.summary;
    state.screen.frames = Number(data.frames || 0);
    if (state.screen.localActive && nextStatus !== "watching") {
      stopScreenTracks();
      return;
    }
    renderScreenStatus();
  }

  function renderScreenStatus() {
    if (!$("screenStatus")) return;
    const status = state.screen.status;
    const selecting = state.screen.selecting;
    const active = state.screen.localActive;
    const held = active || selecting;
    $("screenStatus").textContent = selecting ? "选择区域中" : (active ? "共看中" : (SCREEN_STATUS_TEXT[status] || status));
    const dot = $("screenDot");
    dot.className = `dot ${selecting ? "paused" : status === "watching" ? "on" : status === "paused" ? "paused" : "off"}`;
    $("screenMeta").textContent = selecting
      ? "在预览里拖动框出要看的区域"
      : (status === "watching" && state.screen.frames ? `已看 ${state.screen.frames} 帧 · 画面只在内存里` : "");
    $("screenReason").textContent = state.screen.reason || "";
    $("screenSummary").textContent = state.screen.summary ? `上次共看摘要：${state.screen.summary}` : "";
    $("screenStartBtn").disabled = held;
    $("screenStartBtn").textContent = selecting
      ? "正在框选区域"
      : (active ? "正在共看" : (status === "paused" ? "重新选择屏幕并开始" : "选择屏幕并框选区域"));
    const confirmBtn = $("screenConfirmBtn");
    if (confirmBtn) {
      confirmBtn.hidden = !selecting;
      confirmBtn.disabled = !(selecting && screenCropValid(state.screen.crop));
    }
    $("screenPauseBtn").disabled = !active;
    $("screenStopBtn").disabled = !(held || status === "watching" || status === "paused");
  }

  function stopScreenTracks() {
    if (state.screen.timer) {
      clearInterval(state.screen.timer);
      state.screen.timer = null;
    }
    const stream = state.screen.stream;
    if (stream) {
      try { stream.getTracks().forEach((track) => track.stop()); } catch { /* 忽略 */ }
    }
    state.screen.stream = null;
    state.screen.localActive = false;
    state.screen.selecting = false;
    state.screen.busy = false;
    state.screen.lastSentAt = 0;
    state.screen.lastSentData = "";
    state.screen.lastSignature = null;
    state.screen.crop = null;
    state.screen.dragStart = null;
    const video = $("screenVideo");
    if (video) {
      video.srcObject = null;
    }
    $("screenCropLayer").classList.add("hidden");
    $("screenCropBox").classList.add("hidden");
    $("screenPreviewWrap").classList.add("hidden");
    updateScreenCropUI();
    renderScreenStatus();
  }

  async function refreshScreenState() {
    try {
      const res = await fetch("/api/screen/state");
      if (!res.ok) return null;
      const data = await res.json();
      applyScreenState(data.screen || data);
      return data;
    } catch {
      return null;
    }
  }

  function captureScreenFrame() {
    const video = $("screenVideo");
    if (!video || video.readyState < 2 || !video.videoWidth || !video.videoHeight) return null;
    const crop = state.screen.crop;
    if (!screenCropValid(crop)) return null;
    const sx = Math.max(0, Math.round(crop.x * video.videoWidth));
    const sy = Math.max(0, Math.round(crop.y * video.videoHeight));
    const sw = Math.max(1, Math.min(video.videoWidth - sx, Math.round(crop.w * video.videoWidth)));
    const sh = Math.max(1, Math.min(video.videoHeight - sy, Math.round(crop.h * video.videoHeight)));
    const canvas = $("screenCanvas");
    const maxWidth = 1024;
    const scale = Math.min(1, maxWidth / sw);
    canvas.width = Math.max(1, Math.round(sw * scale));
    canvas.height = Math.max(1, Math.round(sh * scale));
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) return null;
    ctx.drawImage(video, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
    const small = document.createElement("canvas");
    small.width = 32;
    small.height = 18;
    const sctx = small.getContext("2d", { alpha: false });
    let signature = null;
    if (sctx) {
      sctx.drawImage(canvas, 0, 0, small.width, small.height);
      const pixels = sctx.getImageData(0, 0, small.width, small.height).data;
      signature = [];
      for (let i = 0; i < pixels.length; i += 4) {
        signature.push(Math.round(0.299 * pixels[i] + 0.587 * pixels[i + 1] + 0.114 * pixels[i + 2]));
      }
    }
    return { data: canvas.toDataURL("image/jpeg", 0.72), signature };
  }

  function screenSignatureDiff(a, b) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return 1;
    let sum = 0;
    for (let i = 0; i < a.length; i += 1) sum += Math.abs(a[i] - b[i]);
    return sum / a.length / 255;
  }

  async function screenTick() {
    if (!state.screen.localActive || state.screen.busy) return;
    const captured = captureScreenFrame();
    if (!captured) return;
    const { data, signature } = captured;
    const now = Date.now();
    // changed 只表示画面出现值得一看的显著变化，不是每帧都算，更不是到点催她说话。
    const changed = screenSignatureDiff(signature, state.screen.lastSignature) >= 0.12;
    if (!changed && now - state.screen.lastSentAt < 5000) return;
    state.screen.busy = true;
    try {
      const r = await postDeviceJson("/api/screen/frame", {
        image: data,
        mime: "image/jpeg",
        captured_at: now,
        changed,
      });
      if (!r.ok) {
        if (/没有在观看|服务已关闭|请先确认/.test(r.error || "")) {
          stopScreenTracks();
          await refreshScreenState();
        }
        return;
      }
      state.screen.lastSentAt = now;
      state.screen.lastSentData = data;
      state.screen.lastSignature = signature;
    } finally {
      state.screen.busy = false;
    }
  }

  async function startScreenCapture() {
    if (state.screen.localActive || state.screen.selecting) return;
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getDisplayMedia !== "function") {
      toast("当前浏览器不支持屏幕捕获，请用桌面版 Edge/Chrome", "error");
      return;
    }
    let stream;
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({
        video: { displaySurface: "monitor", frameRate: { ideal: 8 }, width: { ideal: 1920 } },
        audio: false,
      });
    } catch (err) {
      if (err && err.name !== "NotAllowedError") toast(`无法开始捕获：${err.message || err}`, "error");
      return;
    }
    const video = $("screenVideo");
    video.srcObject = stream;
    await new Promise((resolve) => {
      if (video.readyState >= 1) { resolve(); return; }
      const timer = setTimeout(resolve, 2000);
      video.addEventListener("loadedmetadata", () => { clearTimeout(timer); resolve(); }, { once: true });
    });
    try { await video.play(); } catch { /* 后续按 readyState 判断 */ }
    state.screen.stream = stream;
    state.screen.localActive = false;
    state.screen.selecting = true;
    state.screen.status = "off";
    state.screen.reason = "";
    state.screen.frames = 0;
    state.screen.lastSentAt = 0;
    state.screen.lastSentData = "";
    state.screen.lastSignature = null;
    state.screen.crop = null;
    state.screen.dragStart = null;
    $("screenPreviewWrap").classList.remove("hidden");
    $("screenCropLayer").classList.remove("hidden");
    $("screenCropBox").classList.add("hidden");
    $("screenCropHint").classList.remove("hidden");
    const track = stream.getVideoTracks()[0];
    if (track) {
      track.addEventListener("ended", () => {
        if (state.screen.selecting) {
          stopScreenTracks();
          refreshScreenState();
        } else if (state.screen.localActive) {
          pauseScreen("共享已关闭或停止");
        }
      });
    }
    updateScreenCropUI();
    renderScreenStatus();
    toast("请在预览画面上拖动，框出你愿意让她看的区域");
  }

  async function confirmScreenSelection() {
    if (!state.screen.stream || !screenCropValid(state.screen.crop)) {
      toast("请先在预览里拖框选区", "error");
      return;
    }
    if (!state.screen.selecting || state.screen.localActive || state.screen.busy) return;
    state.screen.busy = true;
    let r;
    try {
      r = await postDeviceJson("/api/screen/start", {});
    } finally {
      state.screen.busy = false;
    }
    if (!r.ok) {
      toast(r.error || "无法开始屏幕共看", "error");
      stopScreenTracks();
      await refreshScreenState();
      return;
    }
    state.screen.selecting = false;
    state.screen.localActive = true;
    state.screen.status = "watching";
    state.screen.reason = "";
    state.screen.frames = 0;
    state.screen.lastSentAt = 0;
    state.screen.lastSentData = "";
    state.screen.lastSignature = null;
    if (!state.screen.timer) state.screen.timer = setInterval(screenTick, 1000);
    updateScreenCropUI();
    renderScreenStatus();
    screenTick();
  }

  async function pauseScreen(reason) {
    if (!state.screen.localActive) return;
    stopScreenTracks();
    const r = await postDeviceJson("/api/screen/pause", {});
    if (!r.ok) toast(r.error || "暂停屏幕共看失败", "error");
    else if (r.data && r.data.screen) applyScreenState(r.data.screen);
    else {
      state.screen.status = "paused";
      state.screen.reason = reason || "已暂停";
      renderScreenStatus();
    }
  }

  async function stopScreen() {
    stopScreenTracks();
    const r = await postDeviceJson("/api/screen/stop", {});
    if (!r.ok) {
      toast(r.error || "结束屏幕共看失败", "error");
      return;
    }
    if (r.data && r.data.screen) applyScreenState(r.data.screen);
    toast("已结束屏幕共看");
  }

  function describeDeviceIssue(message, emptyScan = false) {
    if (emptyScan) {
      return {
        title: "没有发现 DK-PTPRO",
        text: "先确认设备已开机、没有连在手机上；短按 X 形按键区左下角的震动键切到震动模式。设备开机后 5 分钟内处于广播窗口，稍等几秒再点「扫描设备」。",
      };
    }
    const raw = String(message || "").trim();
    if (/权限|permission|access is denied/i.test(raw)) {
      return { title: "蓝牙权限被拒绝或未开启", text: "请在 Windows 设置中打开蓝牙，并允许应用访问蓝牙，然后重试；仍然失败就关闭占用蓝牙的其他程序。" };
    }
    if (/未安装 bleak/i.test(raw)) {
      return { title: "缺少蓝牙运行库", text: "请确认使用插件自带运行时或已安装 bleak；安装后重新启动春风服务，再点「扫描设备」。" };
    }
    if (/扫描失败|scan failed/i.test(raw)) {
      return { title: "蓝牙扫描失败", text: `${raw}。请确认系统蓝牙已打开，且没有其他程序占用蓝牙适配器，然后重试。` };
    }
    if (/连接.*失败|广播|占用|not found|timeout/i.test(raw)) {
      return { title: "连接设备失败", text: `${raw}。设备可能已断电、超出范围、被手机占用，或不在 5 分钟广播窗口内；长按开机键重启设备后再扫描。` };
    }
    return { title: "设备操作未完成", text: raw || "请稍后重试。" };
  }

  function renderDeviceIssue(issue) {
    const box = $("deviceIssueBox");
    if (!box) return;
    if (!issue) {
      box.classList.add("hidden");
      return;
    }
    $("deviceIssueTitle").textContent = issue.title;
    $("deviceIssueText").textContent = issue.text;
    box.classList.remove("hidden");
  }

  function renderDevice() {
    const dev = state.device;
    const snapshot = state.snapshot;
    const dot = $("deviceDot");
    const connected = isDeviceConnected(snapshot);
    dot.className = `dot ${connected ? "on" : "off"}`;
    $("deviceName").textContent = connected ? (dev.name || "设备") : "未连接设备";
    const kinds = (dev && dev.kinds) || (snapshot && snapshot.device && snapshot.device.kinds) || [];
    $("deviceMeta").textContent = `${connected ? dev.id || "—" : "—"} · ${kinds.map((k) => KIND_TEXT[k] || k).join(" / ") || "无能力"}`;
    $("battery").textContent = dev && dev.battery != null ? `${dev.battery}%` : "—";
    $("drawerDisconnectBtn").classList.toggle("hidden", !connected);
    $("drawerScanBtn").classList.toggle("hidden", connected);

    const outputs = $("outputs");
    const outputsData = (dev && dev.outputs) || {};
    const renderKinds = Object.keys(outputsData).length ? Object.keys(outputsData) : kinds;
    outputs.innerHTML = "";
    for (const kind of renderKinds) {
      const level = Number(outputsData[kind] || 0);
      const row = document.createElement("div");
      row.className = "output-row";
      const name = document.createElement("span");
      name.textContent = KIND_TEXT[kind] || kind;
      const bar = document.createElement("div");
      bar.className = "output-bar";
      const fill = document.createElement("i");
      fill.style.width = `${Math.max(0, Math.min(100, level))}%`;
      bar.appendChild(fill);
      const val = document.createElement("span");
      val.className = "output-val";
      val.textContent = String(level);
      row.append(name, bar, val);
      outputs.appendChild(row);
    }
    renderSafetyStrip(snapshot);
    renderReadiness();
    renderStoppedControls();
    let issue = state.deviceIssue;
    if (!issue && !connected && snapshot && snapshot.last_error && !/^模型|^屏幕/.test(snapshot.last_error)) {
      issue = describeDeviceIssue(snapshot.last_error);
    }
    renderDeviceIssue(issue);
  }

  function renderManual(s) {
    const dev = state.device || (s && s.device) || {};
    const connected = isDeviceConnected(s);
    const panel = $("manualPanel");
    panel.classList.toggle("hidden", !connected);
    if (!connected) {
      stopManualKeepalive(true);
      state.manual.pending = null;
      return;
    }
    const kinds = (dev.kinds || (s.device && s.device.kinds) || []).filter((k) => KIND_TEXT[k]);
    if (!kinds.includes(state.manual.kind)) state.manual.kind = kinds[0] || null;
    const modes = $("manualModes");
    modes.innerHTML = "";
    for (const kind of kinds) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `mode-btn${state.manual.kind === kind ? " active" : ""}`;
      btn.textContent = KIND_TEXT[kind] || kind;
      btn.dataset.kind = kind;
      btn.disabled = s.state === "stopped";
      btn.addEventListener("click", () => {
        stopManualKeepalive(true);
        state.manual.kind = kind;
        renderManual(state.snapshot || s);
      });
      modes.appendChild(btn);
    }
    if (!kinds.length) {
      const none = document.createElement("span");
      none.className = "muted";
      none.textContent = "这台设备没有可识别的输出模式";
      modes.appendChild(none);
    }
    const slider = $("manualLevel");
    slider.max = String(state.caps.max_level);
    const current = Number(slider.value);
    if (!Number.isFinite(current) || current > Number(state.caps.max_level)) slider.value = String(state.caps.max_level);
    $("manualLevelVal").textContent = slider.value;

    const apply = $("manualApplyBtn");
    const hint = $("manualHint");
    const stopped = s.state === "stopped";
    apply.disabled = stopped || !kinds.length;
    const manual = s.state === "active" && s.control_owner === "manual";
    const ai = s.state === "active" && s.control_owner === "ai";
    if (!manual || (state.manual.keep && !kinds.includes(state.manual.keep.kind))) {
      stopManualKeepalive(true);
    }
    if (stopped) {
      hint.textContent = "设备已停止；先点「手动恢复」再继续手动控制。";
      apply.textContent = "先手动恢复";
    } else if (s.state === "connected") {
      hint.textContent = "选择模式与强度，点发送会自动开始手动控制；震动会持续运行，直到调回 0 或按停止。";
      apply.textContent = "开始手动并发送";
    } else if (manual) {
      hint.textContent = "你正手动控制。震动会持续运行，直到把强度调到 0 再发送，或按右下角停止；吮吸是单次动作。";
      apply.textContent = "发送到设备";
    } else if (ai) {
      hint.textContent = "此刻由 AI 带着节奏；点发送会切回手动控制。";
      apply.textContent = "接管并发送";
    } else {
      hint.textContent = "设备连上后可手动控制。";
      apply.textContent = "发送到设备";
    }
    if (state.manual.pending && stopped) state.manual.pending = null;
    if (state.manual.pending && manual) {
      const pending = state.manual.pending;
      state.manual.pending = null;
      sendManualCommand(pending.kind, pending.level);
    }
  }

  function stopManualKeepalive(sendZero = true) {
    const keep = state.manual.keep;
    if (!keep) return;
    clearInterval(keep.timer);
    state.manual.keep = null;
    const s = state.snapshot;
    if (sendZero && s && s.state === "active" && s.control_owner === "manual") {
      wsSend("manual.command", { kind: keep.kind, level: 0, duration_ms: 100 });
    }
  }

  function sendManualCommand(kind, level) {
    const capped = Math.max(0, Math.min(Number(level) || 0, Number(state.caps.max_level) || 0));
    const continuous = ["vibration", "rotation", "linear"].includes(kind) && capped > 0;
    const duration = continuous
      ? Math.min(3000, Number(state.caps.max_command_ms) || 3000)
      : Math.min(1500, Number(state.caps.max_command_ms) || 1500);
    const previous = state.manual.keep;
    if (previous) {
      clearInterval(previous.timer);
      if (previous.kind !== kind) {
        wsSend("manual.command", { kind: previous.kind, level: 0, duration_ms: 100 });
      }
      state.manual.keep = null;
    }
    wsSend("manual.command", { kind, level: capped, duration_ms: duration });
    if (continuous) {
      const timer = setInterval(() => {
        const snap = state.snapshot;
        if (!snap || snap.state !== "active" || snap.control_owner !== "manual") {
          stopManualKeepalive(false);
          return;
        }
        wsSend("manual.command", { kind, level: capped, duration_ms: duration });
      }, Math.max(1200, Math.floor(duration * 0.66)));
      state.manual.keep = { kind, level: capped, timer };
      toast(`${KIND_TEXT[kind] || kind} · 强度 ${capped} 持续运行中`);
    } else if (capped === 0 && previous && previous.kind === kind) {
      toast(`${KIND_TEXT[kind] || kind} 已停止`);
    } else {
      toast(`${KIND_TEXT[kind] || kind} · 强度 ${capped} 已发送`);
    }
  }

  function submitManual() {
    const s = state.snapshot;
    const dev = state.device;
    if (!s || !dev || !isDeviceConnected(s)) {
      toast("设备还没有连上", "error");
      return;
    }
    const kind = state.manual.kind;
    if (!kind) {
      toast("当前设备没有可用的输出模式", "error");
      return;
    }
    const level = Math.max(0, Math.min(Number($("manualLevel").value) || 0, Number(state.caps.max_level) || 0));
    if (s.state === "stopped") {
      toast("先点「手动恢复」再继续手动控制", "error");
      return;
    }
    if (s.state === "active" && s.control_owner === "manual") {
      sendManualCommand(kind, level);
      return;
    }
    if (s.state === "connected" || (s.state === "active" && s.control_owner === "ai")) {
      state.manual.pending = { kind, level };
      if (s.state === "connected") wsSend("session.start", { controller: "manual" });
      else wsSend("control.set", { owner: "manual" });
      return;
    }
    toast("当前状态不能手动控制", "error");
  }

  function renderTimer() {
    const s = state.snapshot;
    const timer = $("sessionTimer");
    if (!s) {
      timer.textContent = "已运行 00:00 / 20:00";
      return;
    }
    const cap = Number(s.session && s.session.cap_ms) || Number(s.caps && s.caps.session_cap_ms) || 1200000;
    const elapsed = s.state === "active" && s.session ? Math.max(0, Number(s.session.elapsed_ms) || 0) : 0;
    timer.textContent = `已运行 ${fmtTime(elapsed)} / ${fmtTime(cap)}`;
  }

  // ------------------------------------------------------------ 多会话侧栏
  const SIDEBAR_KEY = "chunfeng.sidebar.open";

  function fmtConversationTime(ts) {
    const value = Number(ts) || 0;
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    const now = new Date();
    const sameDay = date.toDateString() === now.toDateString();
    if (sameDay) return date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
    return date.toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit" });
  }

  function setSidebarOpen(open, persist = true) {
    state.sidebarOpen = !!open;
    document.body.classList.toggle("sidebar-open", state.sidebarOpen);
    const scrim = $("conversationSidebarScrim");
    if (scrim) scrim.classList.toggle("hidden", !state.sidebarOpen || window.innerWidth >= 900);
    if (persist) {
      try { window.localStorage.setItem(SIDEBAR_KEY, state.sidebarOpen ? "1" : "0"); } catch { /* 忽略 */ }
    }
  }

  function initSidebarState() {
    let saved = null;
    try { saved = window.localStorage.getItem(SIDEBAR_KEY); } catch { /* 忽略 */ }
    const open = saved === null ? window.innerWidth >= 900 : saved === "1";
    setSidebarOpen(open, false);
  }

  function applyConversationsPayload(data) {
    if (!data || typeof data !== "object") return;
    if (Array.isArray(data.conversations)) state.conversations = data.conversations;
    const active = data.active_conversation_id ?? data.active_id;
    if (active !== undefined && active !== null) state.activeConversationId = Number(active);
    renderConversationList();
  }

  function renderConversationList() {
    const box = $("conversationList");
    if (!box) return;
    box.innerHTML = "";
    if (!state.conversations.length) {
      const empty = document.createElement("p");
      empty.className = "conversation-empty";
      empty.textContent = "还没有会话，点上面的「新会话」开始。";
      box.appendChild(empty);
      return;
    }
    for (const conv of state.conversations) {
      const item = document.createElement("div");
      item.className = "conversation-item" + (Number(conv.id) === Number(state.activeConversationId) ? " active" : "");
      item.setAttribute("role", "listitem");
      item.dataset.conversationId = String(conv.id);

      const open = document.createElement("button");
      open.type = "button";
      open.className = "conversation-open";
      open.title = conv.title || "新会话";
      const title = document.createElement("span");
      title.className = "conversation-title";
      title.textContent = conv.title || "新会话";
      const meta = document.createElement("span");
      meta.className = "conversation-meta";
      meta.textContent = `独立聊天 · ${fmtConversationTime(conv.updated_at || conv.created_at)}`;
      open.append(title, meta);
      open.addEventListener("click", () => switchConversation(Number(conv.id)));

      const actions = document.createElement("div");
      actions.className = "conversation-actions";
      const rename = document.createElement("button");
      rename.type = "button";
      rename.className = "conversation-action";
      rename.title = "重命名会话";
      rename.setAttribute("aria-label", `重命名会话 ${conv.title || ""}`);
      rename.textContent = "✎";
      rename.addEventListener("click", (ev) => { ev.stopPropagation(); renameConversation(Number(conv.id)); });
      const del = document.createElement("button");
      del.type = "button";
      del.className = "conversation-action danger";
      del.title = "删除会话（不影响记忆卡）";
      del.setAttribute("aria-label", `删除会话 ${conv.title || ""}`);
      del.textContent = "×";
      del.addEventListener("click", (ev) => { ev.stopPropagation(); deleteConversation(Number(conv.id)); });
      actions.append(rename, del);

      item.append(open, actions);
      box.appendChild(item);
    }
  }

  async function loadConversations() {
    try {
      const res = await fetch("/api/conversations");
      if (res.status === 401) {
        showPairGate();
        return null;
      }
      if (!res.ok) return null;
      const data = await res.json();
      applyConversationsPayload(data);
      return data;
    } catch {
      return null;
    }
  }

  async function exportCurrentConversation(format) {
    const convId = Number(state.activeConversationId);
    if (!convId) {
      toast("还没有可导出的会话", "error");
      return;
    }
    try {
      const res = await fetch(`/api/conversation/export?format=${encodeURIComponent(format)}&conversation_id=${encodeURIComponent(convId)}`);
      if (res.status === 401) {
        showPairGate();
        return;
      }
      if (!res.ok) {
        let message = "导出会话失败";
        try {
          const err = await res.json();
          if (err && err.error) message = err.error;
        } catch { /* 忽略解析失败 */ }
        toast(message, "error");
        return;
      }
      const blob = await res.blob();
      const disposition = res.headers.get("Content-Disposition") || "";
      const match = disposition.match(/filename="?([^";]+)"?/i);
      const filename = match ? match[1] : `chunfeng-conversation-${convId}.${format}`;
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1500);
      toast(`已导出当前会话（${format.toUpperCase()}）`);
    } catch {
      toast("导出会话失败，请检查本机服务连接", "error");
    }
  }

  async function loadConversationHistory(conversationId) {
    if (!conversationId) return false;
    const requestId = ++state.historyRequestId;
    try {
      const res = await fetch(`/api/history?limit=50&conversation_id=${encodeURIComponent(conversationId)}`);
      if (requestId !== state.historyRequestId) return false;
      if (res.status === 401) {
        showPairGate();
        return false;
      }
      if (!res.ok) {
        toast("加载会话记录失败，请稍后重试", "error");
        return false;
      }
      const data = await res.json();
      if (requestId !== state.historyRequestId) return false;
      state.messages.clear();
      for (const msg of data.messages || []) {
        if (msg && msg.message_id) state.messages.set(msg.message_id, msg);
      }
      renderMessages();
      renderConversationList();
      return true;
    } catch {
      if (requestId === state.historyRequestId) toast("加载会话记录失败，请检查本机服务连接", "error");
      return false;
    }
  }

  async function switchConversation(conversationId) {
    if (!conversationId) return;
    if (Number(conversationId) === Number(state.activeConversationId)) {
      if (window.innerWidth < 900) setSidebarOpen(false);
      return;
    }
    if (state.conversationSwitchBusy) return;
    state.conversationSwitchBusy = true;
    try {
      const r = await postDeviceJson("/api/conversations", { action: "select", conversation_id: conversationId });
      if (!r.ok) {
        toast(r.error || "切换会话失败", "error");
        return;
      }
      applyConversationsPayload(r.data);
      const importStatus = document.getElementById("memoryImportStatus");
      if (importStatus) importStatus.textContent = "";
      state.messages.clear();
      renderMessages();
      const loaded = await loadConversationHistory(conversationId);
      if (loaded && window.innerWidth < 900) setSidebarOpen(false);
    } finally {
      state.conversationSwitchBusy = false;
    }
  }

  async function createConversation() {
    const r = await postDeviceJson("/api/conversations", { action: "create", title: "新会话" });
    if (!r.ok) {
      toast(r.error || "新建会话失败", "error");
      return;
    }
    applyConversationsPayload(r.data);
    const created = r.data && r.data.conversation;
    if (created && created.id) {
      state.activeConversationId = Number(created.id);
      state.historyRequestId += 1;
      state.messages.clear();
      renderMessages();
      renderConversationList();
    }
    if (window.innerWidth < 900) setSidebarOpen(false);
    const input = $("chatInput");
    if (input) input.focus();
  }

  async function renameConversation(conversationId) {
    const conv = state.conversations.find((c) => Number(c.id) === Number(conversationId));
    const current = conv ? (conv.title || "新会话") : "新会话";
    const title = window.prompt("会话名称（最多 30 个字）", current);
    if (title === null) return;
    const clean = title.trim();
    if (!clean) {
      toast("会话名称不能为空", "error");
      return;
    }
    const r = await postDeviceJson("/api/conversations", {
      action: "rename",
      conversation_id: conversationId,
      title: clean.slice(0, 30),
    });
    if (!r.ok) {
      toast(r.error || "重命名失败", "error");
      return;
    }
    applyConversationsPayload(r.data);
  }

  async function deleteConversation(conversationId) {
    const conv = state.conversations.find((c) => Number(c.id) === Number(conversationId));
    const label = conv ? (conv.title || "新会话") : "这个会话";
    if (!window.confirm(`删除「${label}」？只删除这条分支的聊天记录和 SurfCore 中对应的当前会话上下文；人格、记忆卡、其它会话和设备状态不会受影响。`)) return;
    const r = await postDeviceJson("/api/conversations", { action: "delete", conversation_id: conversationId });
    if (!r.ok) {
      toast(r.error || "删除会话失败", "error");
      return;
    }
    applyConversationsPayload(r.data);
    await loadConversationHistory(state.activeConversationId);
    if (window.innerWidth < 900) setSidebarOpen(false);
  }

  function chatPayload(text) {
    const payload = { text };
    if (state.activeConversationId) payload.conversation_id = Number(state.activeConversationId);
    return payload;
  }

  function sendChatText(text) {
    return wsSend("chat.send", chatPayload(text));
  }

  function messageDisplayText(msg) {
    return msg.text || (
      msg.streaming ? (msg.final ? "（回复被打断）" : "正在输入…") : ""
    );
  }

  function fmtMessageTime(ts) {
    const value = Number(ts) || 0;
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    const pad = (n) => String(n).padStart(2, "0");
    const hm = `${pad(date.getHours())}:${pad(date.getMinutes())}`;
    const now = new Date();
    const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const dayDiff = Math.round((dayStart(now) - dayStart(date)) / 86400000);
    if (dayDiff === 0) return hm;
    if (dayDiff === 1) return `昨天 ${hm}`;
    if (date.getFullYear() === now.getFullYear()) {
      return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${hm}`;
    }
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${hm}`;
  }

  function updateMessageTime(el, ts) {
    const timeEl = el._msgTime;
    if (!timeEl) return;
    const value = Number(ts) || 0;
    const date = value ? new Date(value) : null;
    const valid = Boolean(value && date && !Number.isNaN(date.getTime()));
    timeEl.hidden = !valid;
    timeEl.textContent = valid ? fmtMessageTime(value) : "";
    if (valid) {
      timeEl.dateTime = date.toISOString();
      timeEl.title = date.toLocaleString("zh-CN", { hour12: false });
    } else {
      timeEl.removeAttribute("datetime");
      timeEl.removeAttribute("title");
    }
  }

  function updateMessageElement(el, msg) {
    const tag = el._msgTag;
    const label = msg.role === "assistant" ? state.persona.display_name || "大肥鱼" : "你";
    if (tag && tag.textContent !== label) tag.textContent = label;
    const textNode = el._msgText;
    if (textNode && textNode.nodeValue !== messageDisplayText(msg)) {
      textNode.nodeValue = messageDisplayText(msg);
    }
    const caret = el._msgCaret;
    if (caret) {
      caret.style.display = msg.role === "assistant" && msg.streaming && !msg.final ? "inline-block" : "none";
    }
    updateMessageTime(el, msg.at);
  }

  function buildMessageElement(msg) {
    const el = document.createElement("div");
    el.className = `msg ${msg.role || "assistant"}`;
    el.dataset.messageId = String(msg.message_id || "");
    if (msg.role === "assistant" || msg.role === "user") {
      const tag = document.createElement("span");
      tag.className = "role-tag";
      el._msgTag = tag;
      el.appendChild(tag);
    }
    const text = document.createElement("div");
    const textNode = document.createTextNode("");
    text.appendChild(textNode);
    el._msgText = textNode;
    if (msg.role === "assistant") {
      const caret = document.createElement("span");
      caret.className = "stream-caret";
      caret.setAttribute("aria-hidden", "true");
      text.appendChild(caret);
      el._msgCaret = caret;
    }
    el.appendChild(text);
    if (msg.role === "assistant" || msg.role === "user") {
      const timeEl = document.createElement("time");
      timeEl.className = "msg-time";
      el._msgTime = timeEl;
      el.appendChild(timeEl);
    }
    updateMessageElement(el, msg);
    return el;
  }

  function syncMessageElement(msg) {
    const box = $("messages");
    if (!box || !msg || !msg.message_id) return;
    const key = String(msg.message_id);
    let el = state.messageNodes.get(key);
    if (!el || !el.isConnected) {
      const keys = Array.from(state.messages.keys());
      if (String(keys[keys.length - 1] || "") !== key) {
        renderMessages();
        return;
      }
      const empty = box.querySelector(".msg-empty");
      if (empty) empty.remove();
      el = buildMessageElement(msg);
      state.messageNodes.set(key, el);
      box.appendChild(el);
      return;
    }
    updateMessageElement(el, msg);
  }

  function scheduleMessageRender(messageId) {
    state.pendingMessageIds.add(messageId);
    if (state.messageRenderFrame) return;
    state.messageRenderFrame = requestAnimationFrame(() => {
      state.messageRenderFrame = 0;
      const box = $("messages");
      const pending = Array.from(state.pendingMessageIds);
      state.pendingMessageIds.clear();
      if (!box) return;
      const wasNearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
      for (const id of pending) {
        const msg = state.messages.get(id);
        if (msg) syncMessageElement(msg);
      }
      if (wasNearBottom) box.scrollTop = box.scrollHeight;
    });
  }

  function renderMessages() {
    const box = $("messages");
    const wasNearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
    if (state.messageRenderFrame) {
      cancelAnimationFrame(state.messageRenderFrame);
      state.messageRenderFrame = 0;
    }
    state.pendingMessageIds.clear();
    state.messageNodes.clear();
    const fragment = document.createDocumentFragment();
    if (state.messages.size === 0) {
      const empty = document.createElement("div");
      empty.className = "msg system msg-empty";
      empty.textContent = "还没有对话。先在右上角「设备控制」里连接设备并开始，或者直接在这里打字聊天。\n按右下角红色「停止」按钮会立即停下设备，但不会打断聊天。";
      fragment.appendChild(empty);
    }
    for (const msg of state.messages.values()) {
      const el = buildMessageElement(msg);
      if (msg.message_id) state.messageNodes.set(String(msg.message_id), el);
      fragment.appendChild(el);
    }
    box.replaceChildren(fragment);
    if (wasNearBottom) box.scrollTop = box.scrollHeight;
  }

  // ------------------------------------------------------------ 模型配置下拉
  function findModelProvider(url) {
    const value = String(url || "").trim();
    for (const [key, preset] of Object.entries(MODEL_PRESETS)) {
      if (preset.baseUrls.includes(value)) return key;
    }
    return "custom";
  }

  function fillModelUrlOptions() {
    const select = $("setModelBaseUrlSelect");
    select.innerHTML = "";
    for (const preset of Object.values(MODEL_PRESETS)) {
      const group = document.createElement("optgroup");
      group.label = preset.label;
      for (const url of preset.baseUrls) {
        const option = document.createElement("option");
        option.value = url;
        option.textContent = url;
        group.appendChild(option);
      }
      select.appendChild(group);
    }
    const custom = document.createElement("option");
    custom.value = "__custom__";
    custom.textContent = "自定义 URL…";
    select.appendChild(custom);
  }

  function fillModelNameOptions(provider, selectedModel) {
    const select = $("setModelNameSelect");
    const preset = MODEL_PRESETS[provider];
    const models = preset ? preset.models : [];
    select.innerHTML = "";
    for (const name of models) {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = name;
      select.appendChild(option);
    }
    const custom = document.createElement("option");
    custom.value = "__custom__";
    custom.textContent = "自定义模型…";
    select.appendChild(custom);
    if (selectedModel && models.includes(selectedModel)) {
      select.value = selectedModel;
    } else if (selectedModel) {
      select.value = "__custom__";
      $("setModelName").value = selectedModel;
    } else if (models.length) {
      select.value = models[0];
      $("setModelName").value = models[0];
    } else {
      select.value = "__custom__";
    }
    toggleModelCustomRows();
  }

  function toggleModelCustomRows() {
    $("setModelBaseUrlCustomRow").classList.toggle("hidden", $("setModelBaseUrlSelect").value !== "__custom__");
    $("setModelNameCustomRow").classList.toggle("hidden", $("setModelNameSelect").value !== "__custom__");
  }

  function syncModelForm(settings) {
    const currentUrl = String(settings["model.base_url"] || "").trim();
    const currentModel = String(settings["model.name"] || "").trim();
    fillModelUrlOptions();
    const provider = currentUrl ? findModelProvider(currentUrl) : "deepseek";
    $("setModelProvider").value = provider;
    if (provider === "custom") {
      $("setModelBaseUrlSelect").value = "__custom__";
      $("setModelBaseUrl").value = currentUrl;
    } else {
      const url = currentUrl || MODEL_PRESETS[provider].baseUrls[0];
      $("setModelBaseUrlSelect").value = url;
      $("setModelBaseUrl").value = url;
    }
    fillModelNameOptions(provider, currentModel);
    $("modelKeyStatus").textContent = settings["model.api_key_set"]
      ? "已保存加密 Key（不会回显）；留空保存则保持不变。"
      : "尚未保存 Key；若服务不需要鉴权可留空。";
  }

  function findScreenProvider(presets, url) {
    const value = String(url || "").trim();
    for (const [key, preset] of Object.entries(presets)) {
      if (preset.baseUrls.includes(value)) return key;
    }
    return "custom";
  }

  function fillScreenUrlOptions(field) {
    const select = $(field.urlSelect);
    select.innerHTML = "";
    for (const preset of Object.values(field.presets)) {
      if (preset.special || !preset.baseUrls.length) continue;
      const group = document.createElement("optgroup");
      group.label = preset.label;
      for (const url of preset.baseUrls) {
        const option = document.createElement("option");
        option.value = url;
        option.textContent = url;
        group.appendChild(option);
      }
      select.appendChild(group);
    }
    const custom = document.createElement("option");
    custom.value = "__custom__";
    custom.textContent = "自定义 URL…";
    select.appendChild(custom);
  }

  function fillScreenModelOptions(field, provider, selectedModel) {
    const select = $(field.modelSelect);
    const input = $(field.modelInput);
    const preset = field.presets[provider];
    const models = preset ? preset.models : [];
    select.innerHTML = "";
    if (provider !== "custom") {
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "请选择模型…";
      select.appendChild(placeholder);
    }
    for (const name of models) {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = name;
      select.appendChild(option);
    }
    const custom = document.createElement("option");
    custom.value = "__custom__";
    custom.textContent = "自定义模型…";
    select.appendChild(custom);
    if (selectedModel && models.includes(selectedModel)) {
      select.value = selectedModel;
      input.value = selectedModel;
    } else if (selectedModel) {
      select.value = "__custom__";
      input.value = selectedModel;
    } else if (provider === "custom") {
      select.value = "__custom__";
      input.value = "";
    } else {
      select.value = "";
      input.value = "";
    }
  }

  function toggleScreenCustomRows(field) {
    $(field.urlCustomRow).classList.toggle("hidden", $(field.urlSelect).value !== "__custom__");
    $(field.modelCustomRow).classList.toggle("hidden", $(field.modelSelect).value !== "__custom__");
  }

  function setScreenPresetVisibility(field, provider) {
    const special = Boolean(field.presets[provider]?.special);
    for (const id of [field.urlRow, field.modelRow, field.keyRow, field.keyStatus]) {
      const el = id ? $(id) : null;
      if (el) el.classList.toggle("hidden", special);
    }
    if (field.note) $(field.note).classList.toggle("hidden", !special);
    if (!special) toggleScreenCustomRows(field);
  }

  function syncScreenPresetForm(field, settings) {
    const url = String(settings[field.urlKey] || "").trim();
    const model = String(settings[field.modelKey] || "").trim();
    const savedProvider = String(settings[field.providerKey] || "").trim().toLowerCase();
    const providerSelect = $(field.providerSelect);
    const urlSelect = $(field.urlSelect);
    const urlInput = $(field.urlInput);
    fillScreenUrlOptions(field);
    providerSelect.innerHTML = "";
    for (const [key, preset] of Object.entries(field.presets)) {
      const option = document.createElement("option");
      option.value = key;
      option.textContent = preset.label;
      providerSelect.appendChild(option);
    }
    const custom = document.createElement("option");
    custom.value = "custom";
    custom.textContent = "自定义";
    providerSelect.appendChild(custom);
    let provider = savedProvider && field.presets[savedProvider]
      ? savedProvider
      : (url ? findScreenProvider(field.presets, url) : Object.keys(field.presets)[0]);
    if (!field.presets[provider] && url) provider = "custom";
    providerSelect.value = provider;
    if (provider === "custom") {
      urlSelect.value = "__custom__";
      urlInput.value = url;
    } else if (field.presets[provider]?.special) {
      urlSelect.value = "";
      urlInput.value = "";
    } else {
      const value = url || field.presets[provider].baseUrls[0];
      urlSelect.value = value;
      urlInput.value = value;
    }
    fillScreenModelOptions(field, provider, model);
    setScreenPresetVisibility(field, provider);
  }

  function renderSettings(data) {
    if (!data) return;
    applyTheme(data.settings ? data.settings.theme : null);
    const context = data.context || {};
    const ctxPersona = context.persona_name || (data.persona && data.persona.display_name) || state.persona.display_name || "大肥鱼";
    state.persona = Object.assign({}, data.persona || state.persona, { display_name: ctxPersona });
    $("personaName").textContent = ctxPersona;
    const personaSource = context.persona_source === "surfcore" ? "SurfCore 当前角色" : "内置人格";
    $("setPersona").textContent = `${ctxPersona}（${personaSource}）`;
    $("setContext").textContent = `${personaSource} · ${context.note || "—"}`;
    const memoryLabels = { surfcore: "SurfCore 统一提供", local: "本地记忆", none: "无" };
    $("setMemorySource").textContent = `${memoryLabels[context.memory_source] || context.memory_source || "—"}${context.memory_chars ? ` · ${context.memory_chars} 字` : ""}`;
    const surf = context.surfcore || {};
    $("setSurfcore").textContent = surf.available
      ? `可用 · ${surf.host || "本机宿主"} · 春风载体`
      : `未使用 · ${surf.status || (surf.snapshot_path ? "未检测到宿主" : "未检测到 SurfCore")}`;
    renderMemoryContext(context);
    $("setBrain").textContent = `${data.brain.provider_id} · ${data.brain.source}`;
    $("setBrainDetail").textContent = data.brain.detail || "";
    const brain = data.brain || {};
    state.readiness.modelReady = Boolean(
      brain.available === true && brain.provider_id && brain.provider_id !== "builtin:placeholder"
    );
    state.readiness.modelProvider = brain.provider_id || "";
    state.readiness.modelDetail = brain.detail || "";
    state.readiness.knownCount = (data.known_devices || []).length;
    renderReadiness();
    const screenAvailable = Boolean(
      data.brain && data.brain.source === "surfcore" && data.brain.available === true
    );
    $("screenOpen").classList.toggle("hidden", !screenAvailable);
    $("screenSettingsSection").classList.toggle("hidden", !screenAvailable);
    if (!screenAvailable) closeModal("screenModal");
    $("brainLocalConfig").classList.toggle("hidden", screenAvailable);
    $("brainSurfcoreNotice").classList.toggle("hidden", !screenAvailable);
    const settings = data.settings || {};
    $("setBrainProvider").value = settings["brain.provider"] || "auto";
    $("setModelEnabled").checked = settings["model.enabled"] === true;
    $("setPersonaName").value = settings["persona.name"] || "大肥鱼";
    $("setPersonaCard").value = settings["persona.card"] || "";
    $("setMemoryCard").value = settings["memory.card"] || "";
    const portraitKey = renderPortraitSelect(settings.portrait);
    state.portrait = portraitKey;
    renderPortrait();
    syncModelForm(settings);
    $("setModelKey").value = "";
    $("setModelKey").placeholder = settings["model.api_key_set"] ? "已设置，留空则不修改" : "未设置";
    renderMemories(data.memories || []);
    $("setDevMode").checked = settings.dev_mode === true;
    const aiSensitivity = Math.max(50, Math.min(200, Number(settings["ai.sensitivity"]) || 100));
    $("setAiSensitivity").value = String(aiSensitivity);
    $("setAiSensitivityLabel").textContent = aiSensitivityLabel(aiSensitivity);
    $("setScreenEnabled").checked = settings["screen.enabled"] === true;
    syncScreenPresetForm(SCREEN_PRESET_FIELDS.vision, settings);
    $("setScreenVisionKey").value = "";
    $("setScreenVisionKey").placeholder = settings["screen.vision_api_key_set"] ? "已设置，留空则不修改" : "未设置（本机模型可不填）";
    $("screenVisionKeyStatus").textContent = settings["screen.vision_api_key_set"]
      ? "已保存加密视觉模型 Key（不会回显）；留空保存则保持不变。"
      : "尚未保存视觉模型 Key；本机无鉴权模型可留空。";
    $("setScreenCloudConsent").checked = settings["screen.cloud_consent"] === true;
    $("setScreenAutoSummary").checked = settings["screen.auto_summary"] !== false;
    $("setScreenProactive").checked = settings["screen.proactive"] !== false;
    $("setDb").textContent = data.db_path || "—";
    $("setHotkey").textContent = data.hotkey || "未启用";
    $("setMock").textContent = data.mock ? "已启用（内置 Mock 适配器）" : "未启用";
    window.ChunfengDeviceTools.renderDeviceBackends(data);
    const devices = (data.device_status && data.device_status.devices) || [];
    renderDeviceList(devices);
    renderKnownDevices(data.known_devices || []);
    const caps = $("setCaps");
    caps.innerHTML = "";
    for (const [key, label] of Object.entries(CAP_LABELS)) {
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = String(data.caps[key] ?? "—");
      caps.append(dt, dd);
    }
  }

  function renderMemoryContext(context) {
    if (!$("memorySource")) return;
    const memoryLabels = { surfcore: "SurfCore 统一提供", local: "本地记忆", none: "无" };
    const surf = context.surfcore || {};
    $("memorySource").textContent = `${memoryLabels[context.memory_source] || context.memory_source || "—"}${context.memory_chars ? ` · ${context.memory_chars} 字` : ""}`;
    $("memorySurfcore").textContent = surf.available
      ? `可用 · ${surf.host || "本机宿主"} · 春风载体`
      : `未使用 · ${surf.status || (surf.snapshot_path ? "未检测到宿主" : "未检测到 SurfCore")}`;
    let note = "";
    if (context.memory_source === "surfcore") {
      note = "当前长期记忆由 SurfCore 统一提供，春风只读；要改 SurfCore 的记忆，请到 SurfCore 的角色/记忆管理界面。下面仍显示内置/兜底的默认记忆卡和本地轻量条目，它们不会覆盖 SurfCore 的记忆。";
    } else if (context.memory_source === "local") {
      note = "当前使用内置/兜底人格与本地记忆：可以编辑默认记忆卡，也可以逐条修改或删除本地记忆条目。";
    } else {
      note = "当前没有读到记忆内容；可以先写下本地记忆条目，或检查 SurfCore 是否正在运行。";
    }
    $("memorySurfcoreNote").textContent = note;
    const link = $("memorySurfcoreLink");
    const host = surf.host || "";
    if (surf.available && /^https?:\/\//i.test(host)) {
      link.href = host;
      link.classList.remove("hidden");
    } else {
      link.removeAttribute("href");
      link.classList.add("hidden");
    }
  }

  function renderMemories(items, editingId = null) {
    const box = $("memoryList");
    if (!box) return;
    box.innerHTML = "";
    if (!items || !items.length) {
      const empty = document.createElement("p");
      empty.className = "muted";
      empty.textContent = "还没有本地记忆。";
      box.appendChild(empty);
      return;
    }
    for (const item of items) {
      if (editingId !== null && item.id === editingId) {
        const li = document.createElement("li");
        li.className = "memory-item editing";
        const row = document.createElement("div");
        row.className = "memory-edit-row";
        const sel = document.createElement("select");
        sel.setAttribute("aria-label", "记忆类型");
        for (const kind of ["偏好", "约定", "边界", "其他"]) {
          const opt = document.createElement("option");
          opt.value = kind;
          opt.textContent = kind;
          sel.appendChild(opt);
        }
        sel.value = ["偏好", "约定", "边界", "其他"].includes(item.kind) ? item.kind : "其他";
        const input = document.createElement("input");
        input.type = "text";
        input.maxLength = 500;
        input.value = item.text || "";
        input.setAttribute("aria-label", "记忆内容");
        row.append(sel, input);
        const actions = document.createElement("div");
        actions.className = "memory-edit-actions";
        const saveBtn = document.createElement("button");
        saveBtn.type = "button";
        saveBtn.className = "secondary-btn";
        saveBtn.textContent = "保存";
        saveBtn.addEventListener("click", async () => {
          const text = input.value.trim();
          if (!text) { toast("记忆内容不能为空", "error"); return; }
          const r = await postDeviceJson("/api/memories/update", { memory_id: item.id, text, kind: sel.value });
          if (!r.ok) { toast(r.error, "error"); return; }
          renderMemories((r.data && r.data.memories) || []);
          toast("已更新该条本地记忆；下一轮对话生效");
        });
        const cancelBtn = document.createElement("button");
        cancelBtn.type = "button";
        cancelBtn.className = "secondary-btn";
        cancelBtn.textContent = "取消";
        cancelBtn.addEventListener("click", () => renderMemories(items));
        actions.append(saveBtn, cancelBtn);
        li.append(row, actions);
        box.appendChild(li);
        continue;
      }
      const li = document.createElement("li");
      li.className = "memory-item";
      const info = document.createElement("div");
      const text = document.createElement("div");
      text.textContent = item.text || "";
      const meta = document.createElement("small");
      meta.textContent = `${item.kind || "其他"} · ${item.created_at ? new Date(item.created_at).toLocaleString() : ""}`;
      info.append(text, meta);
      const actions = document.createElement("div");
      actions.className = "memory-item-actions";
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "secondary-btn";
      editBtn.textContent = "编辑";
      editBtn.addEventListener("click", () => renderMemories(items, item.id));
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "secondary-btn";
      delBtn.textContent = "删除";
      delBtn.addEventListener("click", async () => {
        const r = await postDeviceJson("/api/memories/delete", { memory_id: item.id });
        if (!r.ok) { toast(r.error, "error"); return; }
        renderMemories((r.data && r.data.memories) || []);
        toast("已删除该条本地记忆");
      });
      actions.append(editBtn, delBtn);
      li.append(info, actions);
      box.appendChild(li);
    }
  }

  function renderDeviceList(devices) {
    const box = $("deviceList");
    box.innerHTML = "";
    const current = state.device && state.device.connected ? state.device.id : null;
    if (!devices || !devices.length) {
      const empty = document.createElement("p");
      empty.className = "muted";
      empty.textContent = "还没有扫描结果。点「扫描设备」开始。";
      box.appendChild(empty);
      return;
    }
    for (const dev of devices) {
      const row = document.createElement("div");
      row.className = "device-item";
      const info = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = dev.name || dev.id || "设备";
      const meta = document.createElement("small");
      const kinds = (dev.kinds || []).map((k) => KIND_TEXT[k] || k).join(" / ") || "无能力";
      meta.textContent = `${dev.id || "—"} · ${dev.backend || "—"} · ${kinds}${dev.battery != null ? ` · 电量 ${dev.battery}%` : ""}`;
      info.append(name, meta);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "secondary-btn";
      if (current && current === dev.id) {
        btn.textContent = "已连接";
        btn.disabled = true;
      } else {
        btn.textContent = "连接";
        btn.addEventListener("click", () => connectDevice(dev.id));
      }
      row.append(info, btn);
      box.appendChild(row);
    }
  }

  function formatKnownTime(ms) {
    const number = Number(ms);
    if (!Number.isFinite(number) || number <= 0) return "未知时间";
    try {
      return new Date(number).toLocaleString("zh-CN", { hour12: false });
    } catch {
      return "未知时间";
    }
  }

  function renderKnownDevices(devices) {
    const known = Array.isArray(devices) ? devices : [];
    const targets = [
      { list: "drawerKnownList", count: "drawerKnownCount" },
      { list: "settingsKnownList", count: "settingsKnownCount" },
    ];
    const current = state.device && state.device.connected ? state.device.id : null;
    for (const target of targets) {
      const box = $(target.list);
      const count = $(target.count);
      if (!box) continue;
      box.innerHTML = "";
      if (count) count.textContent = String(known.length);
      if (!known.length) {
        const empty = document.createElement("p");
        empty.className = "muted";
        empty.textContent = "还没有连接记录。连接成功一台设备后会自动出现在这里。";
        box.appendChild(empty);
        continue;
      }
      for (const dev of known) {
        const row = document.createElement("div");
        row.className = "device-item";
        const info = document.createElement("div");
        const name = document.createElement("strong");
        name.textContent = dev.name || dev.id || "设备";
        const meta = document.createElement("small");
        const kinds = (dev.kinds || []).map((k) => KIND_TEXT[k] || k).join(" / ") || "无能力";
        const backend = dev.backend || "—";
        meta.textContent = `${dev.id || "—"} · ${backend} · ${kinds} · 上次连接 ${formatKnownTime(dev.last_connected_at)}`;
        info.append(name, meta);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "secondary-btn";
        if (current && current === dev.id) {
          btn.textContent = "已连接";
          btn.disabled = true;
        } else {
          btn.textContent = "连接";
          btn.addEventListener("click", () => connectDevice(dev.id));
        }
        row.append(info, btn);
        box.appendChild(row);
      }
    }
  }

  function renderFoundDevices(devices) {
    state.foundDevices = Array.isArray(devices) ? devices : [];
    const box = $("drawerFoundList");
    const count = $("drawerFoundCount");
    const panel = $("drawerFoundDevices");
    if (!box || !count || !panel) return;
    box.innerHTML = "";
    count.textContent = String(state.foundDevices.length);
    panel.classList.toggle("hidden", state.foundDevices.length === 0);
    for (const dev of state.foundDevices) {
      const row = document.createElement("div");
      row.className = "device-item";
      const info = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = dev.name || dev.id || "设备";
      const meta = document.createElement("small");
      const kinds = (dev.kinds || []).map((k) => KIND_TEXT[k] || k).join(" / ") || "无能力";
      meta.textContent = `${dev.id || "—"} · ${dev.backend || "—"} · ${kinds}`;
      info.append(name, meta);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "secondary-btn";
      btn.textContent = "连接";
      btn.addEventListener("click", () => connectDevice(dev.id));
      row.append(info, btn);
      box.appendChild(row);
    }
  }

  async function postDeviceJson(url, body) {
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body || {}),
      });
      let data = null;
      try { data = await res.json(); } catch { data = null; }
      if (res.status === 401) {
        showPairGate();
        return { ok: false, error: "需要在电脑端重新配对" };
      }
      if (!res.ok) return { ok: false, error: (data && data.error) || `请求失败（${res.status}）` };
      return { ok: true, data };
    } catch (err) {
      return { ok: false, error: `请求失败：${err}` };
    }
  }

  // ------------------------------------------------------------ M7 视频节奏
  const RHYTHM_SAMPLE_MS = 800;
  const RHYTHM_REASON_TEXT = {
    idle: "打开本地视频并播放后开始分析画面运动量。",
    ok: "节奏正在驱动设备。",
    paused: "视频已暂停或结束：不再更新节奏；设备保持最后强度，要停下请按右下角红色「停止」。",
    age_required: "请先完成 18+ 年龄确认。",
    not_started: "设备已连接但尚未开始互动：请先在「设备控制」里点「开始（AI）」。",
    stopped: "设备已停止：要恢复节奏，请先在设备控制里点手动恢复/开始 AI。",
    manual: "当前是手动控制，节奏不会接管；要恢复请点「还给 AI」。",
    not_ai: "当前不是 AI 控制。",
    disconnected: "设备未连接或已断开。",
    no_device: "设备没有可用的输出能力。",
    pacing: "更新过快，本次未下发（设备最小间隔 700ms）。",
  };
  function rhythmReasonText(reason) {
    return RHYTHM_REASON_TEXT[reason] || `节奏状态：${reason || "未知"}`;
  }
  function renderRhythm(data) {
    if (!data || typeof data !== "object") return;
    state.rhythm.server = data;
    const max = Number(data.max_level) || 20;
    const intensity = Number(data.intensity) || 0;
    const motion = Number(data.motion) || 0;
    $("rhythmMotion").textContent = `${Math.round(motion * 100)}%`;
    $("rhythmLevel").textContent = `${intensity} / ${max}`;
    $("rhythmStage").textContent = data.stage || "待机";
    $("rhythmBarFill").style.width = `${Math.max(0, Math.min(100, (intensity / max) * 100))}%`;
    const dot = $("rhythmDot");
    dot.className = "dot " + (data.applied ? "on" : (data.playing ? "paused" : "off"));
    let status = "未开始";
    if (data.playing && data.applied) status = "节奏驱动中";
    else if (data.playing) status = "分析中 · 未驱动设备";
    else if (data.reason === "paused") status = "视频已暂停";
    else if (data.reason && data.reason !== "idle") status = "待命";
    $("rhythmStatus").textContent = status;
    $("rhythmMeta").textContent = data.kind ? `${data.kind === "vibration" ? "震动" : data.kind} · ${data.stage || ""}` : (data.stage || "");
    $("rhythmReason").textContent = rhythmReasonText(data.reason);
  }
  async function refreshRhythmState() {
    try {
      const res = await fetch("/api/rhythm/state", { cache: "no-store" });
      if (res.ok) renderRhythm(await res.json());
    } catch {
      /* 忽略网络抖动 */
    }
  }
  async function sendRhythm(motion, playing) {
    const r = await postDeviceJson("/api/rhythm", { motion, playing });
    if (r.ok && r.data) renderRhythm(r.data);
    else if (!r.ok) $("rhythmReason").textContent = r.error || "节奏请求失败";
  }
  function computeRhythmMotion() {
    const video = $("rhythmVideo");
    const canvas = $("rhythmCanvas");
    if (!video || !canvas || video.readyState < 2 || !video.videoWidth || !video.videoHeight) return null;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    if (!ctx) return null;
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
    const gray = new Float32Array(canvas.width * canvas.height);
    for (let i = 0, p = 0; i < pixels.length; i += 4, p += 1) {
      gray[p] = pixels[i] * 0.299 + pixels[i + 1] * 0.587 + pixels[i + 2] * 0.114;
    }
    let motion = 0.08;
    const prev = state.rhythm.prevGray;
    if (prev && prev.length === gray.length) {
      let diff = 0;
      for (let i = 0; i < gray.length; i += 1) diff += Math.abs(gray[i] - prev[i]);
      diff /= gray.length;
      // 实测 720p 视频 0.8 秒帧差多数落在 10–40（0–255 灰度），
      // 用 1.5 的静帧死区 + 70 的满量程做一段压缩，避免一有动作就顶到 20 档。
      const norm = Math.max(0, Math.min(1, (diff - 1.5) / 68));
      motion = Math.pow(norm, 0.8);
    }
    state.rhythm.prevGray = gray;
    return motion;
  }
  async function rhythmTick() {
    if ($("rhythmModal").classList.contains("hidden")) return;
    const video = $("rhythmVideo");
    if (!video || video.paused || video.ended) return;
    const motion = computeRhythmMotion();
    if (motion !== null) await sendRhythm(motion, true);
  }
  function stopRhythmTimer() {
    if (state.rhythm.timer) {
      clearInterval(state.rhythm.timer);
      state.rhythm.timer = null;
    }
  }
  function startRhythmTimer() {
    stopRhythmTimer();
    state.rhythm.prevGray = null;
    state.rhythm.timer = setInterval(() => { rhythmTick().catch(() => {}); }, RHYTHM_SAMPLE_MS);
  }
  function onRhythmFile(ev) {
    const file = ev.target.files && ev.target.files[0];
    if (!file) return;
    const video = $("rhythmVideo");
    stopRhythmTimer();
    if (state.rhythm.objectUrl) URL.revokeObjectURL(state.rhythm.objectUrl);
    state.rhythm.objectUrl = URL.createObjectURL(file);
    state.rhythm.prevGray = null;
    video.pause();
    video.src = state.rhythm.objectUrl;
    video.load();
    $("rhythmVideoWrap").classList.remove("hidden");
    $("rhythmFileInfo").textContent = `${file.name} · ${(file.size / 1024 / 1024).toFixed(1)} MB`;
    $("rhythmStatus").textContent = "已载入视频";
    $("rhythmReason").textContent = "点视频播放键开始分析；播放前请先确认设备已连接并处于 AI 控制。";
    $("rhythmMotion").textContent = "0%";
    $("rhythmLevel").textContent = `0 / ${Number((state.rhythm.server && state.rhythm.server.max_level) || state.caps.max_level || 20)}`;
    $("rhythmStage").textContent = "待机";
    $("rhythmBarFill").style.width = "0%";
    $("rhythmDot").className = "dot off";
  }

  async function exportDeviceDiagnostics() {
    return window.ChunfengDeviceTools.exportDeviceDiagnostics();
  }

  async function scanDevices() {
    const btn = $("deviceScanBtn");
    const drawerBtn = $("drawerScanBtn");
    btn.disabled = true;
    if (drawerBtn) drawerBtn.disabled = true;
    toast("正在扫描设备…");
    try {
      const r = await postDeviceJson("/api/device/scan", {});
      if (!r.ok) {
        state.deviceIssue = describeDeviceIssue(r.error);
        renderDeviceIssue(state.deviceIssue);
        toast(r.error, "error");
        return;
      }
      const devices = r.data.devices || [];
      renderFoundDevices(devices);
      if (!devices.length) {
        state.deviceIssue = describeDeviceIssue("", true);
        renderDeviceIssue(state.deviceIssue);
        toast("扫描完成，但没有发现设备；请看抽屉里的排查提示");
      } else {
        state.deviceIssue = null;
        renderDeviceIssue(null);
        toast(`扫描完成，找到 ${devices.length} 台设备`);
      }
      await fetchSettings();
    } finally {
      btn.disabled = false;
      if (drawerBtn) drawerBtn.disabled = false;
    }
  }

  async function connectDevice(deviceId) {
    toast("正在连接设备…");
    const r = await postDeviceJson("/api/device/connect", { device_id: deviceId });
    if (!r.ok) {
      state.deviceIssue = describeDeviceIssue(r.error);
      renderDeviceIssue(state.deviceIssue);
      toast(r.error, "error");
      return;
    }
    state.deviceIssue = null;
    renderDeviceIssue(null);
    toast("设备已连接");
    await fetchSettings();
  }

  async function disconnectDevice() {
    const r = await postDeviceJson("/api/device/disconnect", {});
    if (!r.ok) {
      toast(r.error, "error");
      return;
    }
    toast("设备已断开；需要时点「扫描设备」可重新连接");
    await fetchSettings();
  }

  async function fetchSettings() {
    try {
      const res = await fetch("/api/settings");
      if (res.status === 401) {
        showPairGate();
        return null;
      }
      if (!res.ok) return null;
      const data = await res.json();
      renderSettings(data);
      return data;
    } catch {
      return null;
    }
  }

  // ------------------------------------------------------------ 调试台
  async function refreshDebug() {
    try {
      const res = await fetch("/api/debug");
      if (!res.ok) return;
      const data = await res.json();
      $("dbgSnapshot").textContent = JSON.stringify(data.snapshot, null, 2);
      $("dbgDevice").textContent = JSON.stringify({
        device: data.device,
        caps: data.caps,
        provider: data.provider,
        pending_events: data.pending_events,
        queue: data.queue,
        last_command: data.last_command,
        clients: data.clients,
        server_time: data.server_time,
        hotkey: data.hotkey,
      }, null, 2);
      $("dbgEvents").textContent = JSON.stringify(data.session_events, null, 2);
      $("dbgAudit").textContent = JSON.stringify(data.audit, null, 2);
      $("dbgRaw").textContent = state.raw.join("\n");
    } catch {
      /* 忽略 */
    }
  }

  async function debugAction(action) {
    try {
      const res = await fetch("/api/debug/action", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action }),
      });
      const data = await res.json();
      if (!res.ok) {
        toast(data.error || "动作失败", "error");
      } else {
        toast("已执行调试动作");
      }
      refreshDebug();
    } catch (err) {
      toast(`请求失败：${err}`, "error");
    }
  }

  // ------------------------------------------------------------ 语音转文字（浏览器提供识别，松开后只填入输入框）
  function setVoiceUi(active) {
    const btn = $("micBtn");
    if (!btn) return;
    btn.classList.toggle("listening", active);
    btn.textContent = active ? "松开结束" : "按住说";
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  }

  function voiceSupported() {
    return !!(window.SpeechRecognition || window.webkitSpeechRecognition);
  }

  function stopVoice() {
    const voice = state.voice;
    if (!voice.recognition) return;
    try {
      voice.recognition.stop();
    } catch {
      /* 忽略 */
    }
    voice.active = false;
    setVoiceUi(false);
  }

  function startVoice() {
    const voice = state.voice;
    if (voice.active) return;
    if (state.call.active) {
      toast("连续对话中已自动收音，不需要按住说");
      return;
    }
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      toast("当前浏览器不支持语音识别，请使用 Edge 或 Chrome", "error");
      return;
    }
    const recognition = new Recognition();
    voice.recognition = recognition;
    voice.active = true;
    voice.baseText = $("chatInput").value.trim();
    voice.finalText = "";
    voice.lastText = "";
    recognition.lang = "zh-CN";
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.maxAlternatives = 1;
    recognition.onresult = (event) => {
      let interim = "";
      let finished = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const result = event.results[i];
        if (result.isFinal) finished += result[0].transcript;
        else interim += result[0].transcript;
      }
      voice.finalText += finished;
      const combined = `${voice.finalText}${interim}`.replace(/\s+/g, " ").trim();
      if (!combined) return;
      const base = voice.baseText;
      $("chatInput").value = base ? `${base} ${combined}` : combined;
      resizeChatInput();
      voice.lastText = combined;
    };
    recognition.onerror = (event) => {
      const code = event.error || "unknown";
      if (code === "not-allowed" || code === "service-not-allowed") {
        toast("麦克风权限被拒绝；可在浏览器地址栏的站点设置里允许麦克风", "error");
      } else if (code !== "no-speech" && code !== "aborted") {
        toast(`语音识别不可用：${code}`, "error");
      }
    };
    recognition.onend = () => {
      const hadText = !!voice.lastText;
      voice.recognition = null;
      voice.active = false;
      setVoiceUi(false);
      if (hadText) toast("语音已转成文字，请确认后点发送");
    };
    try {
      recognition.start();
      setVoiceUi(true);
    } catch (err) {
      voice.recognition = null;
      voice.active = false;
      setVoiceUi(false);
      toast(`无法启动语音识别：${err.message || err}`, "error");
    }
  }

  // ------------------------------------------------------------ 连续对话（用户一开口即硬打断 AI 回复）
  function setCallUi(active) {
    const btn = $("callBtn");
    if (btn) {
      btn.classList.toggle("active", active);
      btn.textContent = active ? "结束连续对话" : "连续对话";
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    }
    const mic = $("micBtn");
    if (mic) mic.disabled = active;
  }

  function interruptCallReply() {
    const call = state.call;
    if (call.interruptPromise) return call.interruptPromise;
    const p = postDeviceJson("/api/call/interrupt", {}).finally(() => {
      if (call.interruptPromise === p) call.interruptPromise = null;
    });
    call.interruptPromise = p;
    return p;
  }

  async function sendCallText(text) {
    const call = state.call;
    if (!call.active) return;
    if (call.interruptPromise) {
      try { await call.interruptPromise; } catch { /* 忽略 */ }
    }
    if (!call.active) return;
    const value = String(text || "").trim();
    if (!value) return;
    if (!sendChatText(value)) return;
    const active = state.conversations.find((c) => Number(c.id) === Number(state.activeConversationId));
    if (active && (active.title === "新会话" || !active.title)) {
      active.title = value.slice(0, 24);
      renderConversationList();
    }
  }

  function startCallRecognition() {
    const call = state.call;
    if (!call.active || call.recognition) return;
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      toast("当前浏览器不支持语音识别，请使用 Edge 或 Chrome", "error");
      stopCall({ silent: true });
      return;
    }
    const recognition = new Recognition();
    call.recognition = recognition;
    call.finalBuffer = "";
    recognition.lang = "zh-CN";
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.maxAlternatives = 1;
    recognition.onspeechstart = () => {
      if (!call.active) return;
      // 不判断阶段：可能在流式输出，也可能模型还没吐第一个字；服务端统一处理。
      interruptCallReply();
    };
    recognition.onresult = (event) => {
      let interim = "";
      let finished = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const result = event.results[i];
        if (result.isFinal) finished += result[0].transcript;
        else interim += result[0].transcript;
      }
      // onspeechstart 是主触发；个别浏览器会稍晚触发，这里再兜一次。
      if (call.speaking && !finished && interim) interruptCallReply();
      call.finalBuffer += finished;
      const preview = `${call.finalBuffer}${interim}`.trim();
      if (preview) {
        $("chatInput").value = preview;
        resizeChatInput();
      }
      const text = call.finalBuffer.trim();
      if (text) {
        call.finalBuffer = "";
        $("chatInput").value = "";
        resizeChatInput();
        sendCallText(text);
      }
    };
    recognition.onerror = (event) => {
      const code = event.error || "unknown";
      if (code === "not-allowed" || code === "service-not-allowed") {
        toast("麦克风权限被拒绝；可在浏览器地址栏的站点设置里允许麦克风", "error");
        stopCall({ silent: true });
      } else if (code !== "no-speech" && code !== "aborted") {
        toast(`语音识别不可用：${code}`, "error");
      }
    };
    recognition.onend = () => {
      if (call.recognition === recognition) call.recognition = null;
      if (!call.active) return;
      if (call.restartTimer) clearTimeout(call.restartTimer);
      call.restartTimer = setTimeout(() => {
        call.restartTimer = null;
        if (call.active) startCallRecognition();
      }, 350);
    };
    try {
      recognition.start();
    } catch (err) {
      call.recognition = null;
      toast(`无法启动连续对话：${err.message || err}`, "error");
      stopCall({ silent: true });
    }
  }

  function stopCall(opts = {}) {
    const call = state.call;
    if (!call.active && !call.recognition && !call.restartTimer) return;
    call.active = false;
    call.speaking = false;
    call.finalBuffer = "";
    if (call.restartTimer) {
      clearTimeout(call.restartTimer);
      call.restartTimer = null;
    }
    const recognition = call.recognition;
    call.recognition = null;
    if (recognition) {
      try {
        if (recognition.abort) recognition.abort();
        else recognition.stop();
      } catch {
        /* 忽略 */
      }
    }
    setCallUi(false);
    if (!opts.offline) postDeviceJson("/api/call/mode", { enabled: false });
    if (!opts.silent) toast("连续对话已结束");
  }

  async function startCall() {
    const call = state.call;
    if (call.active) return;
    if (!voiceSupported()) {
      toast("当前浏览器不支持语音识别，请用 Edge 或 Chrome", "error");
      return;
    }
    if (state.voice.active) stopVoice();
    call.active = true;
    call.speaking = false;
    setCallUi(true);
    const result = await postDeviceJson("/api/call/mode", { enabled: true });
    if (!result.ok) {
      call.active = false;
      setCallUi(false);
      toast(result.error || "开启连续对话失败", "error");
      return;
    }
    if (!call.active) return;
    startCallRecognition();
    toast("连续对话已开始：直接说话；AI 回复时你一开口就会立刻打断它");
  }

  // ------------------------------------------------------------ 打开/关闭
  function openDrawer() {
    document.body.classList.add("drawer-open");
    $("drawerScrim").classList.remove("hidden");
  }
  function closeDrawer() {
    document.body.classList.remove("drawer-open");
    $("drawerScrim").classList.add("hidden");
  }
  function modalFocusable(modal) {
    return Array.from(modal.querySelectorAll(
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    )).filter((el) => el.offsetParent !== null || el === document.activeElement);
  }

  function setModalBackgroundInert(activeModal) {
    const app = document.querySelector(".app");
    if (!app) return;
    for (const child of app.children) {
      if (!(child instanceof HTMLElement)) continue;
      child.inert = Boolean(activeModal && child !== activeModal);
    }
  }

  function openModal(id) {
    const modal = $(id);
    if (!modal) return;
    if (state.openModalId && state.openModalId !== id) closeModal(state.openModalId);
    state.modalReturnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    modal.classList.remove("hidden");
    state.openModalId = id;
    setModalBackgroundInert(modal);
    if (id === "debugModal") {
      refreshDebug();
      clearInterval(state.debugTimer);
      state.debugTimer = setInterval(refreshDebug, 1000);
    }
    if (id === "settingsModal") {
      fetchSettings();
      loadShareInfo();
    } else if (id === "rhythmModal") {
      refreshRhythmState();
    } else if (id === "memoryModal") {
      fetchSettings();
    }
    setTimeout(() => {
      if (state.openModalId !== id) return;
      const first = modalFocusable(modal)[0];
      if (first) first.focus();
    }, 30);
  }
  function welcomeSeen() {
    try {
      return localStorage.getItem(WELCOME_KEY) === "1";
    } catch {
      return false;
    }
  }
  function markWelcomeSeen() {
    try {
      localStorage.setItem(WELCOME_KEY, "1");
    } catch {
      /* 本地存储不可用时，仅在本次页面内不重复弹出 */
    }
  }
  function maybeShowWelcome() {
    if (welcomeSeen()) return;
    const modal = $("welcomeModal");
    const ageGate = $("ageGate");
    if (!modal || !ageGate || !ageGate.classList.contains("hidden")) return;
    if (document.body.classList.contains("auth-locked")) return;
    openModal("welcomeModal");
  }
  function closeModal(id) {
    const modal = $(id);
    if (!modal || modal.classList.contains("hidden")) return;
    modal.classList.add("hidden");
    if (state.openModalId === id) {
      state.openModalId = null;
      setModalBackgroundInert(null);
      const previous = state.modalReturnFocus;
      state.modalReturnFocus = null;
      if (previous && document.contains(previous)) {
        try { previous.focus(); } catch { /* 忽略 */ }
      }
    }
    if (id === "welcomeModal") {
      markWelcomeSeen();
      state.welcomeShown = true;
    }
    if (id === "debugModal") {
      clearInterval(state.debugTimer);
      state.debugTimer = null;
    }
    if (id === "rhythmModal") {
      stopRhythmTimer();
      const video = $("rhythmVideo");
      if (video && !video.paused) video.pause();
      sendRhythm(0, false).catch(() => {});
    }
  }

  // ------------------------------------------------------------ 事件绑定
  function bindEvents() {
    $("conversationToggle").addEventListener("click", () => setSidebarOpen(!state.sidebarOpen));
    $("closeConversationSidebar").addEventListener("click", () => setSidebarOpen(false));
    $("conversationSidebarScrim").addEventListener("click", () => setSidebarOpen(false));
    $("newConversationBtn").addEventListener("click", createConversation);
    $("exportConversationTxt").addEventListener("click", () => exportCurrentConversation("txt"));
    $("exportConversationJson").addEventListener("click", () => exportCurrentConversation("json"));
    window.addEventListener("resize", () => {
      const scrim = $("conversationSidebarScrim");
      if (scrim) scrim.classList.toggle("hidden", !state.sidebarOpen || window.innerWidth >= 900);
      renderReadiness();
    });
    $("drawerToggle").addEventListener("click", () => {
      if (document.body.classList.contains("drawer-open")) closeDrawer();
      else openDrawer();
    });
    $("drawerClose").addEventListener("click", closeDrawer);
    $("drawerScrim").addEventListener("click", closeDrawer);

    $("stopBtn").addEventListener("click", () => {
      if (wsSend("stop.request", { source: "button" })) {
        const btn = $("stopBtn");
        btn.classList.add("pressed");
        setTimeout(() => btn.classList.remove("pressed"), 220);
      }
    });

    $("chatForm").addEventListener("submit", (ev) => {
      ev.preventDefault();
      const input = $("chatInput");
      const text = input.value.trim();
      if (!text) return;
      if (state.voice.active) stopVoice();
      if (state.call.active) stopCall({ silent: true });
      if (sendChatText(text)) {
        const active = state.conversations.find((c) => Number(c.id) === Number(state.activeConversationId));
        if (active && (active.title === "新会话" || !active.title)) {
          active.title = text.slice(0, 24);
          renderConversationList();
        }
        input.value = "";
        resizeChatInput();
        input.focus();
      }
    });
    const chatInput = $("chatInput");
    chatInput.addEventListener("input", resizeChatInput);
    chatInput.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
        ev.preventDefault();
        $("chatForm").requestSubmit();
      }
    });

    const mic = $("micBtn");
    mic.addEventListener("contextmenu", (ev) => ev.preventDefault());
    mic.addEventListener("pointerdown", (ev) => {
      if (mic.disabled) return;
      ev.preventDefault();
      try {
        mic.setPointerCapture(ev.pointerId);
      } catch {
        /* 某些旧浏览器不支持 pointer capture */
      }
      startVoice();
    });
    for (const evt of ["pointerup", "pointercancel", "lostpointercapture"]) {
      mic.addEventListener(evt, (ev) => {
        ev.preventDefault();
        stopVoice();
      });
    }
    mic.addEventListener("click", (ev) => ev.preventDefault());
    mic.addEventListener("keydown", (ev) => {
      if ((ev.key === " " || ev.key === "Enter") && !ev.repeat) {
        ev.preventDefault();
        startVoice();
      }
    });
    mic.addEventListener("keyup", (ev) => {
      if (ev.key === " " || ev.key === "Enter") {
        ev.preventDefault();
        stopVoice();
      }
    });

    const callBtn = $("callBtn");
    if (callBtn) {
      callBtn.addEventListener("click", () => {
        if (state.call.active) stopCall();
        else startCall();
      });
    }

    $("startAiBtn").addEventListener("click", () => wsSend("session.start", { controller: "ai" }));
    $("startManualBtn").addEventListener("click", () => wsSend("session.start", { controller: "manual" }));
    $("resumeBtn").addEventListener("click", () => wsSend("session.resume", {}));
    const chatResumeBtn = $("chatResumeBtn");
    if (chatResumeBtn) chatResumeBtn.addEventListener("click", () => wsSend("session.resume", {}));
    $("takeoverBtn").addEventListener("click", () => wsSend("control.set", { owner: "manual" }));
    $("returnAiBtn").addEventListener("click", () => wsSend("control.set", { owner: "ai" }));
    $("signalNearBtn").addEventListener("click", () => sendChatText("我快到了。"));
    $("signalOrgasmBtn").addEventListener("click", () => sendChatText("我到了。"));
    $("signalSlowBtn").addEventListener("click", () => sendChatText("先缓一下。"));

    $("manualLevel").addEventListener("input", (ev) => { $("manualLevelVal").textContent = ev.target.value; });
    $("manualApplyBtn").addEventListener("click", submitManual);

    $("guideOpen").addEventListener("click", () => {
      const details = $("guideOpen").closest("details");
      if (details) details.removeAttribute("open");
      openModal("welcomeModal");
    });
    const welcomeCloseBtn = $("welcomeCloseBtn");
    if (welcomeCloseBtn) welcomeCloseBtn.addEventListener("click", () => closeModal("welcomeModal"));
    const readinessAction = $("readinessAction");
    if (readinessAction) {
      readinessAction.addEventListener("click", () => {
        const action = readinessAction.dataset.action;
        if (action === "reload") {
          location.reload();
        } else if (action === "open-settings") {
          openModal("settingsModal");
          fetchSettings();
        } else {
          openDrawer();
        }
      });
    }
    $("debugOpen").addEventListener("click", () => openModal("debugModal"));
    $("screenOpen").addEventListener("click", () => {
      if ($("screenOpen").classList.contains("hidden")) return;
      openModal("screenModal");
      refreshScreenState();
    });
    $("rhythmOpen").addEventListener("click", () => {
      openModal("rhythmModal");
      refreshRhythmState();
    });
    $("rhythmPickBtn").addEventListener("click", () => $("rhythmFile").click());
    $("rhythmFile").addEventListener("change", onRhythmFile);
    const rhythmVideo = $("rhythmVideo");
    rhythmVideo.addEventListener("play", () => {
      startRhythmTimer();
      rhythmTick().catch(() => {});
    });
    const onRhythmPause = () => {
      stopRhythmTimer();
      state.rhythm.prevGray = null;
      sendRhythm(0, false).catch(() => {});
    };
    rhythmVideo.addEventListener("pause", onRhythmPause);
    rhythmVideo.addEventListener("ended", onRhythmPause);
    rhythmVideo.addEventListener("seeking", () => { state.rhythm.prevGray = null; });
    $("memoryOpen").addEventListener("click", () => {
      openModal("memoryModal");
      fetchSettings();
    });
    $("settingsOpen").addEventListener("click", () => {
      openModal("settingsModal");
      fetchSettings();
      refreshPortraitList();
    });
    $("portraitSelect").addEventListener("change", async (ev) => {
      const next = Object.prototype.hasOwnProperty.call(PORTRAITS, ev.target.value) ? ev.target.value : "placeholder";
      const previous = state.portrait;
      state.portrait = next;
      renderPortrait();
      const r = await postDeviceJson("/api/settings", { portrait: next });
      if (!r.ok) {
        state.portrait = previous;
        $("portraitSelect").value = previous;
        renderPortrait();
        toast(r.error || "保存立绘选择失败", "error");
        return;
      }
      toast("立绘已切换");
    });
    $("portraitImportBtn").addEventListener("click", () => {
      $("portraitFileInput").click();
    });
    $("portraitDeleteBtn").addEventListener("click", async () => {
      const portrait = state.portrait;
      if (!portrait || portrait === "placeholder") {
        toast("默认表情占位不能删除", "error");
        return;
      }
      const item = PORTRAITS[portrait];
      const label = item ? item.label : portrait;
      if (!window.confirm(`确定从列表删除「${label}」吗？\n自定义图片会从本机删除；内置立绘会从可选列表移除（安装包内的原文件仍保留）。`)) return;
      const button = $("portraitDeleteBtn");
      button.disabled = true;
      button.textContent = "删除中…";
      try {
        const r = await postDeviceJson("/api/portraits/delete", { portrait });
        if (!r.ok) {
          toast(r.error || "删除立绘失败", "error");
          return;
        }
        const result = r.data || {};
        applyPortraitList(result.portraits || []);
        state.portrait = renderPortraitSelect(result.portrait || "placeholder");
        renderPortrait();
        toast(`已删除「${label}」`);
        fetchSettings();
      } catch (err) {
        toast(`删除失败：${err}`, "error");
      } finally {
        button.textContent = "删除当前";
        renderPortrait();
      }
    });
    $("portraitFileInput").addEventListener("change", async (ev) => {
      const files = Array.from(ev.target.files || []);
      ev.target.value = "";
      if (!files.length) return;
      const button = $("portraitImportBtn");
      button.disabled = true;
      button.textContent = "导入中…";
      try {
        let imported = 0;
        let last = null;
        for (const file of files) {
          if (file.size > 8 * 1024 * 1024) {
            toast(`${file.name} 超过 8MB，已跳过`, "error");
            continue;
          }
          let data = "";
          try {
            data = await readFileAsDataUrl(file);
          } catch {
            toast(`${file.name} 读取失败`, "error");
            continue;
          }
          const res = await fetch("/api/portraits/upload", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ filename: file.name, data }),
          });
          const result = await res.json().catch(() => ({}));
          if (!res.ok) {
            toast(`${file.name} 导入失败：${result.error || res.status}`, "error");
            continue;
          }
          imported += 1;
          last = result;
        }
        if (last) {
          applyPortraitList(last.portraits || []);
          state.portrait = renderPortraitSelect(last.portrait);
          renderPortrait();
          toast(imported > 1 ? `已导入 ${imported} 张图片，当前使用 ${PORTRAITS[state.portrait].label}` : "图片已导入并切换到当前立绘");
          fetchSettings();
        }
      } catch (err) {
        toast(`导入失败：${err}`, "error");
      } finally {
        button.disabled = false;
        button.textContent = "＋ 添加图片";
      }
    });
    $("screenStartBtn").addEventListener("click", startScreenCapture);
    $("screenConfirmBtn").addEventListener("click", confirmScreenSelection);
    $("screenPauseBtn").addEventListener("click", () => pauseScreen("已暂停"));
    $("screenStopBtn").addEventListener("click", stopScreen);
    $("screenCropLayer").addEventListener("pointerdown", beginScreenCrop);
    $("screenCropLayer").addEventListener("pointermove", moveScreenCrop);
    $("screenCropLayer").addEventListener("pointerup", endScreenCrop);
    $("screenCropLayer").addEventListener("pointercancel", endScreenCrop);
    $("setDeviceBackend").addEventListener("change", async (ev) => {
      const r = await postDeviceJson("/api/settings", { device_backend: ev.target.value });
      if (!r.ok) {
        toast(r.error, "error");
        await fetchSettings();
        return;
      }
      toast("设备后端已切换");
      await fetchSettings();
    });
    $("deviceScanBtn").addEventListener("click", scanDevices);
    $("deviceDisconnectBtn").addEventListener("click", disconnectDevice);
    $("drawerScanBtn").addEventListener("click", scanDevices);
    $("drawerDisconnectBtn").addEventListener("click", disconnectDevice);
    for (const id of ["drawerDiagnosticsBtn", "settingsDiagnosticsBtn"]) {
      const button = $(id);
      if (button) {
        button.addEventListener("click", exportDeviceDiagnostics);
      }
    }
    $("setModelProvider").addEventListener("change", () => {
      const provider = $("setModelProvider").value;
      if (provider === "custom") {
        $("setModelBaseUrlSelect").value = "__custom__";
      } else {
        const preset = MODEL_PRESETS[provider];
        $("setModelBaseUrlSelect").value = preset.baseUrls[0];
        $("setModelBaseUrl").value = preset.baseUrls[0];
        fillModelNameOptions(provider, "");
      }
      toggleModelCustomRows();
    });
    $("setModelBaseUrlSelect").addEventListener("change", () => {
      const value = $("setModelBaseUrlSelect").value;
      if (value === "__custom__") {
        toggleModelCustomRows();
        return;
      }
      const provider = findModelProvider(value);
      $("setModelProvider").value = provider;
      $("setModelBaseUrl").value = value;
      fillModelNameOptions(provider, "");
    });
    $("setModelNameSelect").addEventListener("change", () => {
      toggleModelCustomRows();
    });
    $("saveModelBtn").addEventListener("click", async () => {
      const urlSelect = $("setModelBaseUrlSelect").value;
      const modelSelect = $("setModelNameSelect").value;
      const payload = {
        "brain.provider": $("setBrainProvider").value,
        "model.enabled": $("setModelEnabled").checked,
        "model.base_url": urlSelect === "__custom__" ? $("setModelBaseUrl").value.trim() : urlSelect,
        "model.name": modelSelect === "__custom__" ? $("setModelName").value.trim() : modelSelect,
      };
      const key = $("setModelKey").value.trim();
      if (key) payload["model.api_key"] = key;
      const r = await postDeviceJson("/api/settings", payload);
      if (!r.ok) {
        toast(r.error, "error");
        return;
      }
      toast("人设来源与模型配置已保存");
      await fetchSettings();
    });
    for (const field of Object.values(SCREEN_PRESET_FIELDS)) {
      fillScreenUrlOptions(field);
      $(field.providerSelect).addEventListener("change", () => {
        const provider = $(field.providerSelect).value;
        if (provider === "custom") {
          $(field.urlSelect).value = "__custom__";
          $(field.urlInput).value = "";
        } else if (field.presets[provider]?.special) {
          $(field.urlSelect).value = "";
          $(field.urlInput).value = "";
        } else {
          const preset = field.presets[provider];
          $(field.urlSelect).value = preset.baseUrls[0];
          $(field.urlInput).value = preset.baseUrls[0];
        }
        fillScreenModelOptions(field, provider, "");
        setScreenPresetVisibility(field, provider);
      });
      $(field.urlSelect).addEventListener("change", () => {
        const value = $(field.urlSelect).value;
        if (value === "__custom__") {
          toggleScreenCustomRows(field);
          return;
        }
        const provider = findScreenProvider(field.presets, value);
        $(field.providerSelect).value = provider;
        $(field.urlInput).value = value;
        const currentModel = $(field.modelSelect).value === "__custom__"
          ? $(field.modelInput).value.trim()
          : $(field.modelSelect).value;
        fillScreenModelOptions(field, provider, currentModel);
        toggleScreenCustomRows(field);
      });
      $(field.modelSelect).addEventListener("change", () => {
        toggleScreenCustomRows(field);
      });
    }
    $("saveScreenBtn").addEventListener("click", async () => {
      const visionField = SCREEN_PRESET_FIELDS.vision;
      const pickedUrl = (field) => ($(field.urlSelect).value === "__custom__"
        ? $(field.urlInput).value.trim()
        : $(field.urlSelect).value);
      const pickedModel = (field) => {
        const value = $(field.modelSelect).value;
        return value === "__custom__" || value === "" ? $(field.modelInput).value.trim() : value;
      };
      const visionProvider = $(visionField.providerSelect).value === "dsh" ? "dsh" : "openai";
      const payload = {
        "screen.enabled": $("setScreenEnabled").checked,
        "screen.vision_provider": visionProvider,
        "screen.vision_url": visionProvider === "dsh" ? "" : pickedUrl(visionField),
        "screen.vision_model": visionProvider === "dsh" ? "" : pickedModel(visionField),
        "screen.cloud_consent": $("setScreenCloudConsent").checked,
        "screen.auto_summary": $("setScreenAutoSummary").checked,
        "screen.proactive": $("setScreenProactive").checked,
      };
      const visionKey = $("setScreenVisionKey").value.trim();
      if (visionKey) payload["screen.vision_api_key"] = visionKey;
      const r = await postDeviceJson("/api/settings", payload);
      if (!r.ok) {
        toast(r.error, "error");
        return;
      }
      toast("屏幕共看设置已保存");
      await fetchSettings();
    });
    $("setDevMode").addEventListener("change", async () => {
      const r = await postDeviceJson("/api/settings", { dev_mode: $("setDevMode").checked });
      if (!r.ok) {
        toast(r.error, "error");
        $("setDevMode").checked = !$("setDevMode").checked;
        return;
      }
      toast($("setDevMode").checked ? "开发管理员模式已开启：不写入 SurfCore 记忆卡" : "开发管理员模式已关闭");
    });
    $("memoryImportBtn").addEventListener("click", async () => {
      const button = $("memoryImportBtn");
      const status = $("memoryImportStatus");
      if (!state.activeConversationId) {
        status.textContent = "还没有可导入的当前分支。";
        return;
      }
      const current = state.conversations.find((c) => Number(c.id) === Number(state.activeConversationId));
      const title = current && current.title ? current.title : "当前分支";
      if (!window.confirm(`把当前分支「${title}」的整条对话载入 SurfCore 记忆卡？\n\n只处理当前分支，不改开发模式和自动记忆开关；导入后内容会进入长期记忆。`)) return;
      button.disabled = true;
      status.textContent = "正在导入，请稍候……";
      try {
        const r = await postDeviceJson("/api/memory/import-conversation", {
          conversation_id: Number(state.activeConversationId),
        });
        if (!r.ok) {
          status.textContent = `导入失败：${r.error}`;
          toast(`导入记忆失败：${r.error}`, "error");
          return;
        }
        const d = r.data || {};
        const skipped = Number(d.skipped || 0) > 0 ? `，跳过 ${d.skipped} 条系统或超限消息` : "";
        const devMode = d.no_memory ? "开发管理员模式保持开启，后续新聊天仍不会自动写入记忆" : "开发管理员模式未开启";
        status.textContent = `已导入 ${Number(d.messages || 0)} 条对话消息，新增 ${Number(d.added || 0)} 条记忆${skipped}。${devMode}。`;
        toast("已把当前分支载入记忆卡");
      } catch (error) {
        status.textContent = `导入失败：${error}`;
        toast(`导入记忆失败：${error}`, "error");
      } finally {
        button.disabled = false;
      }
    });
    $("setAiSensitivity").addEventListener("input", () => {
      $("setAiSensitivityLabel").textContent = aiSensitivityLabel($("setAiSensitivity").value);
    });
    $("setAiSensitivity").addEventListener("change", async () => {
      const value = Number($("setAiSensitivity").value);
      const r = await postDeviceJson("/api/settings", { "ai.sensitivity": value });
      if (!r.ok) {
        toast(r.error, "error");
        await fetchSettings();
        return;
      }
      toast(`AI 控制灵敏度已保存：${aiSensitivityLabel(value)}`);
      await fetchSettings();
    });
    $("clearModelKeyBtn").addEventListener("click", async () => {
      if (!window.confirm("确定清除已保存的模型 API Key？")) return;
      const r = await postDeviceJson("/api/settings", { "model.api_key": "" });
      if (!r.ok) {
        toast(r.error, "error");
        return;
      }
      $("setModelKey").value = "";
      toast("已清除模型 API Key");
      await fetchSettings();
    });
    $("savePersonaBtn").addEventListener("click", async () => {
      const payload = {
        "persona.name": $("setPersonaName").value.trim(),
        "persona.card": $("setPersonaCard").value,
      };
      const r = await postDeviceJson("/api/settings", payload);
      if (!r.ok) {
        toast(r.error, "error");
        return;
      }
      toast("内置人格设置已保存");
      await fetchSettings();
    });
    $("resetPersonaBtn").addEventListener("click", async () => {
      const r = await postDeviceJson("/api/settings", {
        "persona.name": "",
        "persona.card": "",
      });
      if (!r.ok) {
        toast(r.error, "error");
        return;
      }
      toast("已恢复默认内置人格卡");
      await fetchSettings();
    });
    $("saveMemoryCardBtn").addEventListener("click", async () => {
      const r = await postDeviceJson("/api/settings", {
        "memory.card": $("setMemoryCard").value,
      });
      if (!r.ok) {
        toast(r.error, "error");
        return;
      }
      toast("默认记忆卡已保存；下一轮对话生效");
      await fetchSettings();
    });
    $("resetMemoryCardBtn").addEventListener("click", async () => {
      const r = await postDeviceJson("/api/settings", { "memory.card": "" });
      if (!r.ok) {
        toast(r.error, "error");
        return;
      }
      toast("已恢复默认记忆卡");
      await fetchSettings();
    });
    $("clearHistoryBtn").addEventListener("click", async () => {
    if (!window.confirm("确定清空当前对话吗？本机聊天记录与 SurfCore 的当前会话上下文都会清空，不可撤销；SurfCore 记忆卡、人格、长期记忆、模型设置或设备状态不会删除。")) return;
      const clearPayload = state.activeConversationId ? { conversation_id: Number(state.activeConversationId) } : {};
      const r = await postDeviceJson("/api/history/clear", clearPayload);
      if (!r.ok) { toast(r.error || "清空失败", "error"); return; }
      state.messages.clear();
      renderMessages();
      const count = (r.data && typeof r.data.count === "number") ? r.data.count : 0;
      toast(`已清空 ${count} 条聊天记录`);
    });
    $("addMemoryBtn").addEventListener("click", async () => {
      const text = $("memoryText").value.trim();
      if (!text) { toast("先写点什么再添加", "error"); return; }
      const r = await postDeviceJson("/api/memories", { text, kind: $("memoryKind").value });
      if (!r.ok) { toast(r.error, "error"); return; }
      $("memoryText").value = "";
      renderMemories((r.data && r.data.memories) || []);
      toast("已加入本地记忆；下一轮对话生效");
    });
    document.querySelectorAll(".theme-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const key = chip.dataset.theme;
        const preset = THEME_PRESETS[key];
        if (preset) applyAndSaveTheme({ preset: key, bg: preset.bg, accent: preset.accent, text: preset.text });
      });
    });
    for (const [id, field] of [["themeAccent", "accent"], ["themeBg", "bg"], ["themeText", "text"]]) {
      $(id).addEventListener("change", (ev) => {
        const current = state.theme || normalizeTheme(null);
        const next = { preset: "custom", bg: current.bg, accent: current.accent, text: current.text };
        next[field] = ev.target.value;
        applyAndSaveTheme(next);
      });
    }
    $("themeReset").addEventListener("click", () => applyAndSaveTheme({ preset: "day" }));
    document.querySelectorAll(".modal-close").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.close));
    });
    document.querySelectorAll(".modal").forEach((modal) => {
      modal.addEventListener("click", (ev) => {
        if (ev.target === modal) closeModal(modal.id);
      });
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Tab" && state.openModalId) {
        const modal = $(state.openModalId);
        if (modal) {
          const items = modalFocusable(modal);
          if (items.length) {
            const first = items[0];
            const last = items[items.length - 1];
            if (!modal.contains(document.activeElement)) {
              ev.preventDefault();
              first.focus();
            } else if (ev.shiftKey && document.activeElement === first) {
              ev.preventDefault();
              last.focus();
            } else if (!ev.shiftKey && document.activeElement === last) {
              ev.preventDefault();
              first.focus();
            }
          }
        }
      }
      if (ev.key === "Escape") {
        if (state.openModalId) {
          ev.preventDefault();
          closeModal(state.openModalId);
          return;
        }
        if (document.body.classList.contains("drawer-open")) closeDrawer();
        if (state.voice.active) stopVoice();
      }
    });

    $("dbgDisconnect").addEventListener("click", () => debugAction("disconnect"));
    $("dbgConnect").addEventListener("click", () => debugAction("connect"));
    $("dbgRefresh").addEventListener("click", refreshDebug);

    $("pairSubmit").addEventListener("click", submitPairCode);
    $("pairCodeInput").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        submitPairCode();
      }
    });
    $("pairCodeInput").addEventListener("input", () => {
      $("pairError").textContent = "";
    });

    $("ageConfirm").addEventListener("click", async () => {
      try {
        const res = await fetch("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ age_confirmed: true }),
        });
        if (res.ok) {
          $("ageGate").classList.add("hidden");
          await fetchSettings();
          maybeShowWelcome();
        } else {
          toast("保存年龄确认失败", "error");
        }
      } catch (err) {
        toast(`请求失败：${err}`, "error");
      }
    });
  }

  // ------------------------------------------------------------ 启动
  async function checkAuthGate() {
    try {
      const res = await fetch("/api/auth/status", { cache: "no-store" });
      if (!res.ok) return false;
      const data = await res.json();
      if (data && data.required && !data.authenticated) {
        document.body.classList.add("auth-locked");
        $("pairGate").classList.remove("hidden");
        setTimeout(() => $("pairCodeInput").focus(), 60);
        return true;
      }
    } catch {
      /* 旧版本服务没有这个接口，按普通本机页面继续 */
    }
    document.body.classList.remove("auth-locked");
    return false;
  }

  async function submitPairCode() {
    const input = $("pairCodeInput");
    const error = $("pairError");
    const code = input.value.trim();
    if (!code) {
      error.textContent = "请输入电脑端显示的配对码";
      input.focus();
      return;
    }
    error.textContent = "";
    try {
      const res = await fetch("/api/auth/pair", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        $("pairGate").classList.add("hidden");
        document.body.classList.remove("auth-locked");
        location.reload();
        return;
      }
      error.textContent = res.status === 429
        ? "尝试次数过多，请稍后再试"
        : (data.error || "配对码不正确");
      input.select();
    } catch {
      error.textContent = "连接服务失败，请确认电脑端春风还在运行";
    }
  }

  async function loadShareInfo() {
    const section = $("shareSettingsSection");
    const disabled = $("shareDisabledNote");
    if (!section || !disabled) return;
    try {
      const res = await fetch("/api/share/info", { cache: "no-store" });
      if (res.status === 401) {
        showPairGate();
        return;
      }
      if (res.ok) {
        const data = await res.json();
        if (data && data.enabled) {
          section.classList.remove("hidden");
          disabled.classList.add("hidden");
          $("shareUrl").textContent = data.url
            || (data.tailscale_ip ? "未就绪：请确认服务以 --share 启动" : "未就绪：请先启动 Tailscale");
          $("shareCode").textContent = data.pair_code || "—";
          state.readiness.share = { enabled: true, url: data.url || "", tailscale_ip: data.tailscale_ip || "" };
          renderReadiness();
          return;
        }
      }
    } catch {
      /* 忽略；未开启手机访问时显示说明 */
    }
    section.classList.add("hidden");
    disabled.classList.remove("hidden");
    state.readiness.share = { enabled: false };
    renderReadiness();
  }

  async function resetSharePairing() {
    if (!window.confirm("重置后，已配对的手机需要重新输入新配对码。继续吗？")) return;
    const btn = $("shareResetBtn");
    if (btn) btn.disabled = true;
    try {
      const res = await fetch("/api/share/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      const data = await res.json().catch(() => ({}));
      if (res.status === 401) {
        showPairGate();
        return;
      }
      if (!res.ok) {
        window.alert(data.error || "重置失败");
        return;
      }
      $("shareUrl").textContent = data.url || $("shareUrl").textContent;
      $("shareCode").textContent = data.pair_code || "—";
      window.alert("已重置。请用新的配对码重新配对手机。");
    } catch {
      window.alert("重置失败，请确认电脑端春风还在运行");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function init() {
    bindEvents();
    resizeChatInput();
    if (await checkAuthGate()) return;
    initSidebarState();
    const shareResetBtn = $("shareResetBtn");
    if (shareResetBtn) shareResetBtn.addEventListener("click", resetSharePairing);
    if (!voiceSupported()) {
      const mic = $("micBtn");
      mic.disabled = true;
      mic.textContent = "语音不可用";
      mic.title = "当前浏览器不支持语音识别（请使用 Edge 或 Chrome）";
    $("voiceHint").textContent = "当前浏览器不支持语音识别；可换用 Edge 或 Chrome。语音只转文字，不会自动发送；需要停下请按页面右下角的停止按钮。";
    }
    applyTheme({ preset: "day" });
    await loadPortraits();
    const settings = await fetchSettings();
    if (!settings || !settings.settings || settings.settings.age_confirmed !== true) {
      $("ageGate").classList.remove("hidden");
    }
    await loadConversations();
    await loadConversationHistory(state.activeConversationId);
    if (window.innerWidth >= 1200) openDrawer();
    await loadShareInfo();
    maybeShowWelcome();
    connectWs();
    setInterval(() => renderTimer(), 250);
    window.addEventListener("focus", refreshPortraitList);
    // 目录里直接放入的图片也要自动出现：定时轻量刷新列表，不依赖文档可见性事件。
    setInterval(refreshPortraitList, 15000);
  }

  window.addEventListener("DOMContentLoaded", init);
})();
