/**
 * 春风 · 伴侣网页 — SurfCore 扩展宿主。
 *
 * 职责只有一个：托管启动 / 健康检查 / 守护本机春风 Spring 网页服务。
 * 它不替代 SurfCore，也不修改人格、记忆或对话；春风网页本身仍是独立的本机服务。
 *
 * 配置（SurfCore extensions.json 中 chunfeng-web 的 config，可在 SurfCore 扩展配置里改）：
 *   projectDir: chunfeng-m5 仓库目录；必须显式配置或设置 CHUNFENG_HOME
 *   port: 监听端口，默认 8765
 *   python: 可执行文件，留空优先使用随插件携带的 runtime\python\python.exe
 *   share: 是否带 --share（默认 false，不自动开放 Tailscale）
 *   autoStart: 是否随 SurfCore 启动自动守护（默认 true）
 *   db: 可选，--db 参数（测试或自定义数据目录用）
 *   device: 可选，mock / intiface / dk-ptpro
 *
 * 路由（由 SurfCore 挂到 /dsh-surfcore/ext/chunfeng-web/...）：
 *   GET  /status   当前服务健康、是否由扩展托管、PID、配置与最近日志
 *   POST /start    若服务不健康则启动，最多等待 8 秒
 *   POST /stop     只停止由扩展拉起的子进程；外部手动启动的服务不强行停止
 *   POST /restart  只重启由扩展托管的子进程
 */
import fs from "node:fs";
import path from "node:path";
import http from "node:http";
import crypto from "node:crypto";
import { spawn, execFile, execFileSync, spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const DEFAULT_PORT = 8765;
const LOG_LIMIT = 80;
const EXTENSION_DIR = path.dirname(fileURLToPath(import.meta.url));
const BUNDLED_PYTHON = process.platform === "win32"
  ? path.join(EXTENSION_DIR, "runtime", "python", "python.exe")
  : path.join(EXTENSION_DIR, "runtime", "python", "bin", "python3");
const BUNDLED_RUNTIME_DIR = path.join(EXTENSION_DIR, "runtime", "python");
const BUNDLED_RUNTIME_VERSION = "3.12.10-bleak3.1.0";

function defaultDataDir() {
  if (process.env.CHUNFENG_DATA_DIR) return process.env.CHUNFENG_DATA_DIR;
  if (process.platform === "win32") {
    const base = process.env.LOCALAPPDATA || process.env.APPDATA;
    if (base) return path.join(base, "Chunfeng");
  }
  const xdg = process.env.XDG_DATA_HOME;
  if (xdg) return path.join(xdg, "chunfeng");
  return path.join(process.env.HOME || process.cwd(), ".local", "share", "chunfeng");
}

function readConfig(api) {
  let raw = {};
  try { raw = api.config?.get?.() || {}; } catch { raw = {}; }
  const projectDir = String(raw.projectDir || process.env.CHUNFENG_HOME || "").trim();
  const portRaw = Number(raw.port || process.env.CHUNFENG_PORT || DEFAULT_PORT);
  const port = Number.isInteger(portRaw) && portRaw >= 1 && portRaw <= 65535 ? portRaw : DEFAULT_PORT;
  const device = ["mock", "intiface", "dk-ptpro"].includes(String(raw.device || "")) ? String(raw.device) : "";
  return {
    projectDir,
    port,
    python: String(raw.python || process.env.CHUNFENG_PYTHON || ""),
    share: raw.share === true,
    autoStart: raw.autoStart !== false,
    allowBuiltinFallback: raw.allowBuiltinFallback === true,
    db: String(raw.db || ""),
    dataDir: String(raw.dataDir || process.env.CHUNFENG_DATA_DIR || defaultDataDir()),
    device,
  };
}

function ensureStagedRuntime(cfg) {
  if (!fs.existsSync(BUNDLED_PYTHON)) return "";
  const runtimeRoot = path.join(cfg.dataDir, "runtime");
  const stagedDir = path.join(runtimeRoot, "python");
  const stamp = path.join(runtimeRoot, "version.txt");
  const stagedPython = path.join(stagedDir, "python.exe");
  try {
    if (fs.existsSync(stagedPython) && fs.existsSync(stamp)
      && fs.readFileSync(stamp, "utf8").trim() === BUNDLED_RUNTIME_VERSION) {
      return stagedPython;
    }
    fs.rmSync(runtimeRoot, { recursive: true, force: true });
    fs.mkdirSync(runtimeRoot, { recursive: true });
    fs.cpSync(BUNDLED_RUNTIME_DIR, stagedDir, { recursive: true });
    fs.writeFileSync(stamp, BUNDLED_RUNTIME_VERSION, "utf8");
    return stagedPython;
  } catch (error) {
    appendLog(`[supervisor] 暂存内置运行库失败：${String(error?.message ?? error)}`);
    return "";
  }
}

function findPython(cfg, stagedPython = "") {
  const home = process.env.USERPROFILE || process.env.HOME || "";
  const localAppData = process.env.LOCALAPPDATA || "";
  const candidates = [
    cfg.python,
    process.env.CHUNFENG_PYTHON,
    stagedPython,
    BUNDLED_PYTHON,
    process.env.DSH_PYTHON,
    path.join(cfg.projectDir, ".venv", "Scripts", "python.exe"),
    path.join(cfg.projectDir, ".venv", "bin", "python"),
    path.join(cfg.dataDir, ".venv", "Scripts", "python.exe"),
    path.join(cfg.dataDir, ".venv", "bin", "python"),
    home && path.join(home, ".dsh", "dsh-runtimes", "dsh-primary-runtime", "dependencies", "python", "python.exe"),
    process.platform === "win32" ? "python" : "python3",
  ].filter(Boolean);
  for (const candidate of candidates) {
    if (!path.isAbsolute(candidate)) return candidate;
    try { if (fs.existsSync(candidate)) return candidate; } catch {}
  }
  return "python";
}

function checkSurfCoreCompatibility(api) {
  const root = api.paths?.pluginRoot;
  if (!root) {
    return { ok: false, message: "无法定位 SurfCore 插件目录；请确认 SurfCore 版本提供 api.paths.pluginRoot" };
  }
  try {
    const chatSource = fs.readFileSync(path.join(root, "lib", "pet-chat.js"), "utf8");
    const apiSource = fs.readFileSync(path.join(root, "lib", "pet-api.js"), "utf8");
    const markers = [
      ["carrier === 'chunfeng'", "pet-chat 未包含春风载体支持"],
      ["voice_cue", "pet-chat 未包含 voice_cue 能力"],
      ["sessionId", "pet-chat 未包含多会话 sessionId 能力"],
      ["/screen/chat", "pet-api 未包含屏幕共看路由"],
      ["/history/clear", "pet-api 未包含按会话清理历史路由"],
      ["importConversationMemory", "pet-chat 未包含手动载入对话记忆能力"],
      ["/memory/import", "pet-api 未包含手动载入对话记忆路由"],
    ];
    const missing = [];
    for (const [marker, label] of markers) {
      const source = marker.startsWith("/") ? apiSource : chatSource;
      if (!source.includes(marker)) missing.push(label);
    }
    if (missing.length) {
      return {
        ok: false,
        missing,
        message: `当前 SurfCore 未安装春风载体兼容补丁（缺少：${missing.join("、")}）。请按 README 应用补丁，或在扩展配置中设置 allowBuiltinFallback=true 以仅用内置兜底模式运行。`,
      };
    }
    return { ok: true, missing: [], message: "SurfCore 春风载体能力完整" };
  } catch (error) {
    return {
      ok: false,
      missing: ["pet-chat.js / pet-api.js 不可读"],
      message: `读取 SurfCore 载体文件失败：${String(error?.message ?? error)}`,
    };
  }
}

function checkHealth(port, timeoutMs = 1500) {
  return new Promise((resolve) => {
    const req = http.get({ host: "127.0.0.1", port, path: "/api/state", timeout: timeoutMs }, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => { if (body.length < 200000) body += chunk; });
      res.on("end", () => {
        if (res.statusCode !== 200) { resolve(false); return; }
        try {
          const data = JSON.parse(body);
          resolve(Boolean(data && data.snapshot && data.snapshot.device));
        } catch { resolve(false); }
      });
    });
    req.on("timeout", () => { req.destroy(); resolve(false); });
    req.on("error", () => resolve(false));
  });
}

function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

async function waitHealthy(port, timeoutMs = 8000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await checkHealth(port)) return true;
    await sleep(250);
  }
  return false;
}

function killProcessTree(pid) {
  return new Promise((resolve) => {
    if (!pid) { resolve(); return; }
    if (process.platform === "win32") {
      execFile("taskkill", ["/PID", String(pid), "/T", "/F"], { windowsHide: true }, () => resolve());
      return;
    }
    try { process.kill(-pid, "SIGTERM"); } catch { try { process.kill(pid, "SIGTERM"); } catch {} }
    resolve();
  });
}

function killProcessTreeSync(pid) {
  if (!pid) return;
  if (process.platform === "win32") {
    try { execFileSync("taskkill", ["/PID", String(pid), "/T", "/F"], { windowsHide: true, stdio: "ignore" }); } catch {}
    return;
  }
  try { process.kill(-pid, "SIGTERM"); } catch { try { process.kill(pid, "SIGTERM"); } catch {} }
}

function waitForExit(child, timeoutMs = 5000) {
  return new Promise((resolve) => {
    if (!child || child.exitCode !== null) { resolve(true); return; }
    let timer = null;
    const onExit = () => { if (timer) clearTimeout(timer); resolve(true); };
    child.once("exit", onExit);
    timer = setTimeout(() => {
      child.off("exit", onExit);
      resolve(false);
    }, timeoutMs);
  });
}

function requestGracefulShutdown(port, token, timeoutMs = 5000) {
  return new Promise((resolve) => {
    if (!token) {
      resolve({ ok: false, error: "没有管理令牌（不是由本扩展启动的服务，或服务版本过旧）" });
      return;
    }
    const req = http.request({
      host: "127.0.0.1",
      port,
      path: "/api/admin/shutdown",
      method: "POST",
      timeout: timeoutMs,
      headers: {
        "Content-Type": "application/json",
        "X-Chunfeng-Admin-Token": token,
      },
    }, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => { if (body.length < 10000) body += chunk; });
      res.on("end", () => {
        try {
          const data = JSON.parse(body || "{}");
          if (res.statusCode === 200 && data.ok) resolve({ ok: true });
          else resolve({ ok: false, error: data.error || `HTTP ${res.statusCode}` });
        } catch {
          resolve({ ok: false, error: `HTTP ${res.statusCode}` });
        }
      });
    });
    req.on("timeout", () => { req.destroy(); resolve({ ok: false, error: "优雅关闭请求超时" }); });
    req.on("error", (error) => resolve({ ok: false, error: String(error?.message ?? error) }));
    req.end("{}");
  });
}

const SYNC_SHUTDOWN_HELPER = [
  "const http=require('node:http');",
  "const [p,t]=process.argv.slice(1);",
  "const req=http.request({host:'127.0.0.1',port:Number(p),path:'/api/admin/shutdown',method:'POST',",
  "headers:{'Content-Type':'application/json','X-Chunfeng-Admin-Token':t}},",
  "res=>{res.resume();res.on('end',()=>process.exit(res.statusCode===200?0:2));});",
  "req.on('error',()=>process.exit(3));req.setTimeout(6000,()=>{req.destroy();process.exit(4);});req.end('{}');",
].join("");

function requestGracefulShutdownSync(port, token) {
  if (!token) return false;
  try {
    const result = spawnSync(process.execPath, ["-e", SYNC_SHUTDOWN_HELPER, String(port), token], {
      windowsHide: true,
      stdio: "ignore",
      timeout: 7000,
    });
    return result.status === 0;
  } catch {
    return false;
  }
}

function sendJson(res, status, payload) {
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
  });
  res.end(JSON.stringify(payload));
}

export async function activate(api) {
  const state = {
    child: null,
    managed: false,
    stopping: false,
    disposed: false,
    lastError: "",
    logs: [],
    startedAt: null,
    timer: null,
    consecutiveFailures: 0,
    nextAttemptAt: 0,
    adminToken: "",
  };

  function appendLog(line) {
    const text = String(line ?? "").trimEnd();
    if (!text) return;
    const stamped = `[${new Date().toISOString()}] ${text}`;
    state.logs.push(stamped);
    if (state.logs.length > LOG_LIMIT) state.logs.splice(0, state.logs.length - LOG_LIMIT);
    try {
      fs.mkdirSync(api.dataDir, { recursive: true });
      fs.appendFileSync(path.join(api.dataDir, "spring.log"), stamped + "\n", "utf8");
    } catch {}
  }

  function spawnService() {
    if (state.disposed || state.stopping) return null;
    if (state.child && state.child.exitCode === null) return state.child;
    const cfg = readConfig(api);
    const compat = checkSurfCoreCompatibility(api);
    if (!compat.ok && cfg.allowBuiltinFallback !== true) {
      state.lastError = compat.message;
      appendLog(`[supervisor] ${state.lastError}`);
      return null;
    }
    if (!cfg.projectDir) {
      state.lastError = "未配置项目目录：请在 SurfCore 扩展设置里填写 projectDir（春风项目根目录），或设置环境变量 CHUNFENG_HOME";
      appendLog(`[supervisor] ${state.lastError}`);
      return null;
    }
    if (!fs.existsSync(path.join(cfg.projectDir, "chunfeng_m5"))) {
      state.lastError = `找不到项目目录：${cfg.projectDir}（应包含 chunfeng_m5 子目录）`;
      appendLog(`[supervisor] ${state.lastError}`);
      return null;
    }
    const explicitPython = cfg.python || process.env.CHUNFENG_PYTHON;
    const stagedPython = explicitPython ? "" : ensureStagedRuntime(cfg);
    const python = findPython(cfg, stagedPython);
    const stagedRuntime = path.join(cfg.dataDir, "runtime", "python");
    const bundledRoots = [stagedRuntime, BUNDLED_RUNTIME_DIR];
    const absolutePython = path.isAbsolute(python) ? path.resolve(python).toLowerCase() : "";
    const usedRuntimeRoot = bundledRoots.find((root) => {
      const normalized = path.resolve(root).toLowerCase();
      return absolutePython === normalized || absolutePython.startsWith(normalized + path.sep);
    });
    const usesBundled = Boolean(usedRuntimeRoot);
    const bundledSite = usedRuntimeRoot ? path.join(usedRuntimeRoot, "Lib", "site-packages") : "";
    const pythonPathParts = [process.env.PYTHONPATH, cfg.projectDir];
    if (usesBundled) pythonPathParts.push(bundledSite);
    const adminToken = crypto.randomBytes(24).toString("hex");
    const args = ["-m", "chunfeng_m5", "--port", String(cfg.port), "--no-browser", "--no-tray"];
    if (cfg.share) args.push("--share");
    if (cfg.db) args.push("--db", cfg.db);
    if (cfg.device) args.push("--device", cfg.device);
    state.lastError = "";
    state.startedAt = Date.now();
    state.usedPython = python;
    state.adminToken = adminToken;
    try { fs.mkdirSync(cfg.dataDir, { recursive: true }); } catch {}
    const child = spawn(python, args, {
      cwd: cfg.projectDir,
      env: {
        ...process.env,
        PYTHONUNBUFFERED: "1",
        PYTHONPATH: pythonPathParts.filter(Boolean).join(path.delimiter),
        CHUNFENG_DATA_DIR: cfg.dataDir,
        CHUNFENG_ADMIN_TOKEN: adminToken,
      },
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    });
    state.child = child;
    state.managed = true;
    appendLog(`[supervisor] spawned pid=${child.pid} python=${python} port=${cfg.port} share=${cfg.share}`);
    child.stdout?.on("data", (chunk) => appendLog(String(chunk).trimEnd()));
    child.stderr?.on("data", (chunk) => appendLog(String(chunk).trimEnd()));
    child.on("error", (error) => {
      state.lastError = String(error?.message ?? error);
      appendLog(`[supervisor] spawn error: ${state.lastError}`);
      if (state.child === child) state.child = null;
    });
    child.on("exit", (code, signal) => {
      appendLog(`[supervisor] exit code=${code} signal=${signal || ""}`);
      if (state.child === child) {
        state.child = null;
        if (state.adminToken === adminToken) state.adminToken = "";
      }
      if (!state.disposed && !state.stopping) {
        state.consecutiveFailures += 1;
        state.nextAttemptAt = Date.now() + Math.min(30000, 2000 * state.consecutiveFailures);
      }
    });
    return child;
  }

  async function currentStatus() {
    const cfg = readConfig(api);
    const healthy = await checkHealth(cfg.port);
    if (healthy) {
      state.consecutiveFailures = 0;
      state.lastError = "";
    }
    const running = Boolean(state.child && state.child.exitCode === null);
    return {
      ok: true,
      healthy,
      managed: Boolean(running && state.managed),
      pid: running ? state.child.pid : null,
      port: cfg.port,
      url: `http://127.0.0.1:${cfg.port}/`,
      projectDir: cfg.projectDir,
      python: state.usedPython || findPython(cfg),
      dataDir: cfg.dataDir,
      compatibility: checkSurfCoreCompatibility(api),
      allowBuiltinFallback: cfg.allowBuiltinFallback,
      share: cfg.share,
      autoStart: cfg.autoStart,
      adminControlled: Boolean(state.adminToken),
      lastError: state.lastError,
      startedAt: state.startedAt,
      logs: state.logs.slice(-20),
    };
  }

  async function ensureStarted() {
    const cfg = readConfig(api);
    if (await checkHealth(cfg.port)) return currentStatus();
    if (state.child && state.child.exitCode === null) {
      await waitHealthy(cfg.port, 8000);
      return currentStatus();
    }
    state.consecutiveFailures = 0;
    spawnService();
    await waitHealthy(cfg.port, 8000);
    return currentStatus();
  }

  async function stopManaged() {
    const child = state.child;
    if (!child || child.exitCode !== null) {
      state.child = null;
      const cfg = readConfig(api);
      const healthy = await checkHealth(cfg.port);
      return {
        ok: true,
        stopped: false,
        healthy,
        note: healthy ? "服务不是由本扩展启动，未强制停止" : "服务本来就没有运行",
      };
    }
    state.stopping = true;
    const pid = child.pid;
    appendLog(`[supervisor] stopping managed pid=${pid}`);
    const cfg = readConfig(api);
    const graceful = await requestGracefulShutdown(cfg.port, state.adminToken);
    if (!graceful.ok) {
      state.stopping = false;
      state.lastError = `未能确认设备已归零，拒绝强制结束：${graceful.error}`;
      appendLog(`[supervisor] ${state.lastError}`);
      return { ok: false, stopped: false, healthy: await checkHealth(cfg.port), error: state.lastError };
    }
    // The admin endpoint returns only after app.shutdown() has sent stop.system
    // and closed the device transport. A short wait lets Python exit cleanly;
    // a later taskkill is only a fallback after that confirmation.
    const exitedCleanly = await waitForExit(child, 5000);
    if (!exitedCleanly) {
      appendLog(`[supervisor] pid=${pid} did not exit after graceful shutdown; killing after device confirmation`);
      await killProcessTree(pid);
      await Promise.race([waitForExit(child, 1000), sleep(600)]);
    }
    state.stopping = false;
    if (state.child === child) state.child = null;
    state.adminToken = "";
    return { ok: true, stopped: true, zeroed: true, healthy: await checkHealth(readConfig(api).port) };
  }

  async function supervise() {
    if (state.disposed || state.stopping) return;
    const cfg = readConfig(api);
    if (!cfg.autoStart) return;
    let healthy = false;
    try { healthy = await checkHealth(cfg.port); } catch {}
    if (healthy) {
      state.consecutiveFailures = 0;
      state.lastError = "";
      return;
    }
    if (state.child && state.child.exitCode === null) return; // 启动中或等待进程退出
    if (Date.now() < state.nextAttemptAt) return;
    appendLog("[supervisor] service not healthy; attempting start");
    state.nextAttemptAt = Date.now() + 15000;
    spawnService();
  }

  api.registerRoute("GET", "/status", async (req, res) => {
    sendJson(res, 200, await currentStatus());
  });
  api.registerRoute("POST", "/start", async (req, res) => {
    try { sendJson(res, 200, await ensureStarted()); }
    catch (error) { state.lastError = String(error?.message ?? error); sendJson(res, 500, { ok: false, error: state.lastError }); }
  });
  api.registerRoute("POST", "/stop", async (req, res) => {
    try { sendJson(res, 200, await stopManaged()); }
    catch (error) { sendJson(res, 500, { ok: false, error: String(error?.message ?? error) }); }
  });
  api.registerRoute("POST", "/restart", async (req, res) => {
    try {
      const stopped = await stopManaged();
      if (!stopped.ok) { sendJson(res, 500, stopped); return; }
      await sleep(400);
      sendJson(res, 200, await ensureStarted());
    } catch (error) { sendJson(res, 500, { ok: false, error: String(error?.message ?? error) }); }
  });

  api.onDispose?.(() => {
    state.disposed = true;
    if (state.timer) clearInterval(state.timer);
    const child = state.child;
    if (child && child.exitCode === null) {
      const cfg = readConfig(api);
      const zeroed = requestGracefulShutdownSync(cfg.port, state.adminToken);
      if (zeroed) {
        appendLog("[supervisor] disposed after graceful device-zero shutdown");
        killProcessTreeSync(child.pid);
      } else {
        appendLog("[supervisor] graceful shutdown failed during dispose; leaving child running to avoid unzeroed device");
      }
    }
  });

  const initial = readConfig(api);
  if (initial.autoStart) {
    state.timer = setInterval(() => { void supervise(); }, 15000);
    void supervise();
  }
  api.log(`[chunfeng-web] 已注册托管；project=${initial.projectDir} port=${initial.port} autoStart=${initial.autoStart} share=${initial.share}`);
}
