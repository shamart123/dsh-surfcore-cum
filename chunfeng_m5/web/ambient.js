/* 春风·伴侣 · 网页端常驻环境声
 * 纯合成环境底床（空气、低频、温暖和声垫），无外部音频文件。
 * 默认开启：在用户第一次点击/按键后启动（浏览器自动播放限制），随后持续循环，
 * 直到页面关闭；用户也可以在顶栏或设置中关闭。
 * 不依赖消息、模型或设备；所有节点都在浏览器本地生成，不发送任何数据。
 */
(() => {
  "use strict";

  const KEY_ENABLED = "chunfeng.ambient.enabled";
  const KEY_VOLUME = "chunfeng.ambient.volume";
  const DEFAULT_VOLUME = 0.5;
  const MASTER_SCALE = 1.4;

  const state = {
    enabled: true,
    volume: DEFAULT_VOLUME,
    ctx: null,
    graph: null,
    started: false,
    suspendedByUs: false,
    starting: null,
  };

  const $ = (id) => document.getElementById(id);

  function readPrefs() {
    try {
      const storedEnabled = window.localStorage.getItem(KEY_ENABLED);
      if (storedEnabled === "0") state.enabled = false;
      if (storedEnabled === "1") state.enabled = true;
      const rawVolume = window.localStorage.getItem(KEY_VOLUME);
      if (rawVolume !== null) {
        const n = Number(rawVolume);
        if (Number.isFinite(n)) state.volume = Math.max(0, Math.min(1, n / 100));
      }
    } catch {
      /* localStorage 不可用时使用默认值 */
    }
  }

  function savePref(key, value) {
    try {
      window.localStorage.setItem(key, String(value));
    } catch {
      /* 忽略 */
    }
  }

  function mulberry32(a) {
    return function () {
      a |= 0;
      a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function createNoiseBuffer(ctx, seconds, stereo, seed) {
    const rng = mulberry32(seed);
    const sr = ctx.sampleRate;
    const len = Math.floor(sr * seconds);
    const buf = ctx.createBuffer(stereo ? 2 : 1, len, sr);
    for (let c = 0; c < buf.numberOfChannels; c++) {
      const d = buf.getChannelData(c);
      let brown = 0;
      for (let i = 0; i < len; i++) {
        const white = rng() * 2 - 1;
        brown = (brown + 0.02 * white) / 1.02;
        d[i] = brown;
      }
      let sum = 0;
      for (let i = 0; i < len; i++) sum += d[i] * d[i];
      const rms = Math.sqrt(sum / len) || 1;
      for (let i = 0; i < len; i++) d[i] *= 0.1 / rms;
    }
    return buf;
  }

  function makeReverbImpulse(ctx, seed) {
    const rng = mulberry32(seed ^ 0x51ed270b);
    const sr = ctx.sampleRate;
    const len = Math.floor(sr * 1.9);
    const buf = ctx.createBuffer(2, len, sr);
    for (let c = 0; c < 2; c++) {
      const d = buf.getChannelData(c);
      for (let i = 0; i < len; i++) {
        const t = i / len;
        d[i] = (rng() * 2 - 1) * Math.pow(1 - t, 2.6) * 0.65;
      }
    }
    return buf;
  }

  function targetGain() {
    return Math.max(0.0001, state.volume * MASTER_SCALE);
  }

  function buildGraph(ctx) {
    const sources = [];

    const master = ctx.createGain();
    master.gain.value = 0.0001;
    const comp = ctx.createDynamicsCompressor();
    comp.threshold.value = -18;
    comp.knee.value = 20;
    comp.ratio.value = 2.2;
    comp.attack.value = 0.01;
    comp.release.value = 0.4;
    master.connect(comp);
    comp.connect(ctx.destination);

    const reverb = ctx.createConvolver();
    reverb.buffer = makeReverbImpulse(ctx, 20261222);
    const reverbGain = ctx.createGain();
    reverbGain.gain.value = 1;
    reverb.connect(reverbGain);
    reverbGain.connect(master);

    // 1) 低频空气底噪：房间的体积感，长期铺底
    const air = ctx.createBufferSource();
    air.buffer = createNoiseBuffer(ctx, 4.6, true, 20261222 + 11);
    air.loop = true;
    const airLp = ctx.createBiquadFilter();
    airLp.type = "lowpass";
    airLp.frequency.value = 360;
    airLp.Q.value = 0.35;
    const airGain = ctx.createGain();
    airGain.gain.value = 0.2;
    air.connect(airLp);
    airLp.connect(airGain);
    airGain.connect(master);
    air.start();
    sources.push(air);

    // 空气缓慢起伏（不是节奏，只是呼吸感）
    const airLfo = ctx.createOscillator();
    airLfo.type = "sine";
    airLfo.frequency.value = 0.028;
    const airLfoGain = ctx.createGain();
    airLfoGain.gain.value = 0.035;
    airLfo.connect(airLfoGain);
    airLfoGain.connect(airGain.gain);
    airLfo.start();
    sources.push(airLfo);

    // 2) 空气流动：中频很轻的一层
    const flow = ctx.createBufferSource();
    flow.buffer = createNoiseBuffer(ctx, 3.8, true, 20261222 + 23);
    flow.loop = true;
    const flowFilter = ctx.createBiquadFilter();
    flowFilter.type = "bandpass";
    flowFilter.frequency.value = 1250;
    flowFilter.Q.value = 0.55;
    const flowGain = ctx.createGain();
    flowGain.gain.value = 0.038;
    flow.connect(flowFilter);
    flowFilter.connect(flowGain);
    flowGain.connect(master);
    const flowSend = ctx.createGain();
    flowSend.gain.value = 0.25;
    flowGain.connect(flowSend);
    flowSend.connect(reverb);
    flow.start();
    sources.push(flow);

    const flowLfo = ctx.createOscillator();
    flowLfo.type = "sine";
    flowLfo.frequency.value = 0.017;
    const flowLfoGain = ctx.createGain();
    flowLfoGain.gain.value = 170;
    flowLfo.connect(flowLfoGain);
    flowLfoGain.connect(flowFilter.frequency);
    flowLfo.start();
    sources.push(flowLfo);

    // 3) 低频嗡声：只是一个很低的持续房间底嗡，不是节奏
    const humFilter = ctx.createBiquadFilter();
    humFilter.type = "lowpass";
    humFilter.frequency.value = 210;
    humFilter.Q.value = 0.3;
    const humGain = ctx.createGain();
    humGain.gain.value = 0.042;
    humFilter.connect(humGain);
    humGain.connect(master);
    for (const [freq, level] of [[48, 0.55], [96, 0.16], [144, 0.05]]) {
      const o = ctx.createOscillator();
      o.type = "sine";
      o.frequency.value = freq;
      const g = ctx.createGain();
      g.gain.value = level;
      o.connect(g);
      g.connect(humFilter);
      o.start();
      sources.push(o);
    }

    // 4) 温暖和声垫：没有旋律，不抢聊天；缓慢变化
    const padFilter = ctx.createBiquadFilter();
    padFilter.type = "lowpass";
    padFilter.frequency.value = 480;
    padFilter.Q.value = 0.35;
    const padGain = ctx.createGain();
    padGain.gain.value = 0.062;
    padFilter.connect(padGain);
    padGain.connect(master);
    const padSend = ctx.createGain();
    padSend.gain.value = 0.55;
    padGain.connect(padSend);
    padSend.connect(reverb);
    const notes = [[73.42, 0.42], [110.0, 0.25], [146.83, 0.2], [185.0, 0.12], [220.0, 0.07]];
    for (const [freq, level] of notes) {
      for (const [detune, mul] of [[0.997, 1], [1.004, 0.55]]) {
        const o = ctx.createOscillator();
        o.type = "sine";
        o.frequency.value = freq * detune;
        const g = ctx.createGain();
        g.gain.value = level * mul;
        o.connect(g);
        if (ctx.createStereoPanner) {
          const pan = ctx.createStereoPanner();
          pan.pan.value = ((freq * detune) % 0.8) - 0.4;
          g.connect(pan);
          pan.connect(padFilter);
        } else {
          g.connect(padFilter);
        }
        o.start();
        sources.push(o);
      }
    }

    // 极慢的音量漂流，避免死板
    const padLfo = ctx.createOscillator();
    padLfo.type = "sine";
    padLfo.frequency.value = 0.023;
    const padLfoGain = ctx.createGain();
    padLfoGain.gain.value = 0.014;
    padLfo.connect(padLfoGain);
    padLfoGain.connect(padGain.gain);
    padLfo.start();
    sources.push(padLfo);

    return { master, sources };
  }

  function ensureContext() {
    if (state.ctx) return state.ctx;
    const Ctor = window.AudioContext || window.webkitAudioContext;
    if (!Ctor) return null;
    try {
      const ctx = new Ctor();
      const graph = buildGraph(ctx);
      state.ctx = ctx;
      state.graph = graph;
      return ctx;
    } catch {
      state.ctx = null;
      state.graph = null;
      return null;
    }
  }

  async function ensureStarted() {
    if (!state.enabled) return;
    if (state.starting) return state.starting;
    state.starting = (async () => {
      const ctx = ensureContext();
      if (!ctx || !state.graph) return;
      try {
        if (ctx.state === "suspended") await ctx.resume();
      } catch {
        /* 等下一次用户手势 */
      }
      if (!state.enabled) return;
      const now = ctx.currentTime;
      const master = state.graph.master.gain;
      const target = targetGain();
      master.cancelScheduledValues(now);
      master.setValueAtTime(Math.max(master.value, 0.0001), now);
      master.exponentialRampToValueAtTime(target, now + 3.0);
      state.started = true;
      state.suspendedByUs = false;
      updateUi();
    })();
    try {
      await state.starting;
    } finally {
      state.starting = null;
    }
  }

  function setEnabled(next) {
    state.enabled = !!next;
    savePref(KEY_ENABLED, state.enabled ? "1" : "0");
    if (state.ctx && state.graph) {
      const now = state.ctx.currentTime;
      const master = state.graph.master.gain;
      master.cancelScheduledValues(now);
      master.setValueAtTime(Math.max(master.value, 0.0001), now);
      master.exponentialRampToValueAtTime(0.0001, now + 1.2);
      if (!state.enabled) {
        state.started = false;
        setTimeout(() => {
          if (!state.enabled && state.ctx && state.ctx.state === "running") {
            state.ctx.suspend().catch(() => {});
            state.suspendedByUs = true;
          }
        }, 1400);
      }
    }
    updateUi();
  }

  function setVolume(next) {
    state.volume = Math.max(0, Math.min(1, Number(next)));
    savePref(KEY_VOLUME, Math.round(state.volume * 100));
    if (state.ctx && state.graph && state.enabled) {
      const now = state.ctx.currentTime;
      state.graph.master.gain.cancelScheduledValues(now);
      state.graph.master.gain.setTargetAtTime(targetGain(), now, 0.08);
    }
    updateUi();
  }

  function updateUi() {
    const toggle = $("ambientToggle");
    if (toggle) {
      let label = "环境声·关";
      if (state.enabled) label = state.started ? "环境声·开" : "环境声·待启";
      toggle.textContent = label;
      toggle.classList.toggle("ambient-on", state.enabled);
      toggle.setAttribute("aria-pressed", state.enabled ? "true" : "false");
      toggle.title = state.enabled
        ? "环境声常驻：页面打开期间持续播放；点击可关闭"
        : "环境声已关闭；点击可开启";
    }
    const cb = $("setAmbientEnabled");
    if (cb) cb.checked = state.enabled;
    const slider = $("setAmbientVolume");
    if (slider) slider.value = String(Math.round(state.volume * 100));
    const label = $("setAmbientVolumeLabel");
    if (label) label.textContent = `${Math.round(state.volume * 100)}%`;
  }

  function bind() {
    readPrefs();

    const toggle = $("ambientToggle");
    if (toggle) {
      toggle.addEventListener("click", () => {
        if (state.enabled) {
          setEnabled(false);
        } else {
          setEnabled(true);
          void ensureStarted();
        }
      });
    }

    const cb = $("setAmbientEnabled");
    if (cb) {
      cb.addEventListener("change", () => {
        setEnabled(cb.checked);
        if (cb.checked) void ensureStarted();
      });
    }

    const slider = $("setAmbientVolume");
    if (slider) {
      slider.addEventListener("input", () => {
        setVolume(Number(slider.value) / 100);
      });
    }

    // 浏览器不允许没有用户手势就自动出声：在第一次点击/按键时启动。
    window.addEventListener(
      "pointerdown",
      (ev) => {
        const target = ev.target;
        if (target && target.closest && target.closest("#ambientToggle")) return;
        if (state.enabled) void ensureStarted();
      },
      { capture: true, passive: true }
    );
    window.addEventListener(
      "keydown",
      (ev) => {
        const target = document.activeElement;
        if (target && target.id === "ambientToggle") return;
        if (state.enabled) void ensureStarted();
      },
      true
    );

    // 页面被关闭时释放音频（浏览器本身也会停止）
    window.addEventListener("pagehide", () => {
      try {
        if (state.ctx) state.ctx.close();
      } catch {
        /* 忽略 */
      }
      state.ctx = null;
      state.graph = null;
      state.started = false;
    });

    updateUi();
  }

  window.__chunfengAmbient = {
    get enabled() { return state.enabled; },
    get started() { return state.started; },
    get state() { return state.ctx ? state.ctx.state : "none"; },
    ensureStarted,
    setEnabled,
    setVolume,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bind);
  } else {
    bind();
  }
})();
