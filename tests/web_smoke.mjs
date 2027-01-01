// 浏览器端最小冒烟测试：不依赖第三方包，Node 18+ 运行。
// 用法：node tests/web_smoke.mjs
// 覆盖 ambient.js 的 DOM/WebAudio 初始化与偏好保存；app.js 的声音探针做静态约束检查。
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const web = path.join(here, "..", "chunfeng_m5", "web");

function makeParam(value = 0) {
  return {
    value,
    cancelScheduledValues() {},
    setValueAtTime(v) { this.value = v; },
    exponentialRampToValueAtTime(v) { this.value = v; },
    setTargetAtTime(v) { this.value = v; },
  };
}

class MockAudioContext {
  constructor() {
    this.sampleRate = 8000;
    this.currentTime = 0;
    this.state = "suspended";
    this.destination = { connect() {} };
    this.sources = [];
  }
  createBuffer(channels, length) {
    const data = Array.from({ length: channels }, () => new Float32Array(length));
    return { numberOfChannels: channels, length, sampleRate: this.sampleRate, getChannelData: (c) => data[c] };
  }
  createGain() { return { gain: makeParam(1), connect() {} }; }
  createDynamicsCompressor() {
    return { threshold: makeParam(-24), knee: makeParam(30), ratio: makeParam(12), attack: makeParam(0.003), release: makeParam(0.25), connect() {} };
  }
  createConvolver() { return { buffer: null, connect() {} }; }
  createBufferSource() {
    const source = { buffer: null, loop: false, started: false, connect() {}, start() { this.started = true; } };
    this.sources.push(source);
    return source;
  }
  createBiquadFilter() { return { type: "lowpass", frequency: makeParam(350), Q: makeParam(1), connect() {} }; }
  createOscillator() {
    const osc = { type: "sine", frequency: makeParam(440), started: false, connect() {}, start() { this.started = true; } };
    this.sources.push(osc);
    return osc;
  }
  createStereoPanner() { return { pan: makeParam(0), connect() {} }; }
  async resume() { this.state = "running"; }
  async suspend() { this.state = "suspended"; }
  async close() { this.state = "closed"; }
}

function makeDom(storage) {
  const listeners = {};
  const elements = {};
  for (const id of ["ambientToggle", "setAmbientEnabled", "setAmbientVolume", "setAmbientVolumeLabel"]) {
    elements[id] = {
      id,
      textContent: "",
      value: "50",
      checked: true,
      title: "",
      listeners: {},
      classList: { toggle() {} },
      setAttribute() {},
      addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); },
    };
  }
  const window = {
    localStorage: {
      getItem: (key) => (Object.prototype.hasOwnProperty.call(storage, key) ? storage[key] : null),
      setItem: (key, value) => { storage[key] = String(value); },
    },
    AudioContext: MockAudioContext,
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
  };
  const document = {
    readyState: "complete",
    getElementById: (id) => elements[id] || null,
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
  };
  return { window, document, elements, listeners };
}

const ambientSource = fs.readFileSync(path.join(web, "ambient.js"), "utf8");
async function loadAmbient(storage) {
  const dom = makeDom(storage);
  const context = vm.createContext({
    window: dom.window,
    document: dom.document,
    setTimeout,
    clearTimeout,
    console,
  });
  vm.runInContext(ambientSource, context, { filename: "ambient.js" });
  return { ...dom, api: dom.window.__chunfengAmbient };
}

{
  const storage = {};
  const { api, elements, window } = await loadAmbient(storage);
  assert.equal(api.enabled, true);
  assert.equal(api.started, false);
  await api.ensureStarted();
  assert.equal(api.started, true);
  assert.equal(api.state, "running");
  assert.equal(elements.ambientToggle.textContent, "环境声·开");
  assert.equal(elements.setAmbientVolumeLabel.textContent, "50%");
  api.setVolume(0.25);
  assert.equal(storage["chunfeng.ambient.volume"], "25");
  assert.equal(elements.setAmbientVolumeLabel.textContent, "25%");
  api.setEnabled(false);
  assert.equal(storage["chunfeng.ambient.enabled"], "0");
  assert.equal(elements.ambientToggle.textContent, "环境声·关");
  assert.ok(window);
}

{
  // 同一浏览器存储重新加载后仍应保持“关闭”偏好。
  const storage = { "chunfeng.ambient.enabled": "0", "chunfeng.ambient.volume": "25" };
  const { api, elements } = await loadAmbient(storage);
  assert.equal(api.enabled, false);
  assert.equal(elements.setAmbientVolumeLabel.textContent, "25%");
  await api.ensureStarted();
  assert.equal(api.started, false);
}

{
  // 正式版已移除界面测试工具与陪伴音效，不能留下可触发入口或播放逻辑。
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  const app = fs.readFileSync(path.join(web, "app.js"), "utf8");
  for (const removed of ["setSoundEnabled", "setSoundVolume", "simConnectBtn", "simStopBtn", "测试工具（不会真的控制设备）", "陪伴音效（本地声音）"]) {
    assert.ok(!html.includes(removed), `正式版 index.html 不应再出现：${removed}`);
  }
  for (const removed of ["window.__chunfengSound", "playVoiceCue", "loadSoundManifest", "simulateEvent", "VOICE_CUE_GAIN"]) {
    assert.ok(!app.includes(removed), `正式版 app.js 不应再包含：${removed}`);
  }
}

{
  // 屏幕共看只在真正走 SurfCore 主脑时显示；内置模式默认隐藏入口和设置区。
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  const app = fs.readFileSync(path.join(web, "app.js"), "utf8");
  assert.match(html, /id="screenOpen"[^>]*class="ghost-btn hidden"/);
  assert.match(html, /id="screenSettingsSection" class="hidden"/);
  for (const marker of [
    'data.brain.source === "surfcore"',
    "data.brain.available === true",
    'closeModal("screenModal")',
  ]) {
    assert.ok(app.includes(marker), `app.js 缺少屏幕共看显隐约束：${marker}`);
  }
}

{
  // 手机配对凭证可以在电脑端重置；旧手机会因旧 token 失效而需要重新配对。
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  const app = fs.readFileSync(path.join(web, "app.js"), "utf8");
  assert.match(html, /id="shareResetBtn"/);
  for (const marker of ["resetSharePairing", "/api/share/reset"]) {
    assert.ok(app.includes(marker), `app.js 缺少手机配对重置约束：${marker}`);
  }
}

{
  // 连续对话模式：入口、自动听写发送、流式回复与用户开口即硬打断。
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  const app = fs.readFileSync(path.join(web, "app.js"), "utf8");
  assert.match(html, /id="callBtn"/);
  for (const marker of [
    "/api/call/mode",
    "/api/call/interrupt",
    "startCallRecognition",
    "interruptCallReply",
    "onspeechstart",
    "stream-caret",
  ]) {
    assert.ok(app.includes(marker) || html.includes(marker), `缺少连续对话约束：${marker}`);
  }
}

{
  // 设备连续活跃 20 分钟自动停机；界面显示已运行/上限并展示 session_cap 停机原因。
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  const app = fs.readFileSync(path.join(web, "app.js"), "utf8");
  assert.match(html, /id="sessionTimer"[^>]*>已运行 00:00 \/ 20:00</);
  assert.ok(app.includes("session_cap"), "app.js 应展示 session_cap 停止原因");
  assert.ok(app.includes("session.cap_ms") || app.includes("caps.session_cap_ms"), "计时上限应读取会话/配置");
  assert.ok(html.includes("达到 20:00 会自动停机"), "计时器说明应写明自动停机");
  assert.ok(html.includes("本地软件无法验证真实年龄"), "年龄确认应如实说明无法核验");
  assert.ok(html.includes("本地软件无法核验真实年龄"), "年龄确认应如实说明无法核验");
}

console.log("web smoke ok: ambient.js 初始化/偏好/关闭态 + 正式版已移除测试工具与陪伴音效 + 屏幕/配对重置约束 + 连续对话入口/硬打断约束");

{
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  const css = fs.readFileSync(path.join(web, "styles.css"), "utf8");
  const app = fs.readFileSync(path.join(web, "app.js"), "utf8");
  assert.ok(app.includes("fmtMessageTime"));
  assert.ok(app.includes("msg-time"));
  assert.ok(css.includes(".msg .msg-time"));
  assert.ok(app.includes("updateMessageTime"));
}
