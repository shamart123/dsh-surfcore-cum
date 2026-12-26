/**
 * 春风·伴侣 — DeepSeek Harness 插件 Host 入口。
 *
 * 只做一件事：把春风 Spring 本机网页服务拉起、守护、优雅停掉。
 * 不修改人格、记忆或对话；SurfCore 仍是可选后端，Spring 会自己检测。
 */
import fs from "node:fs";
import path from "node:path";
import http from "node:http";
import crypto from "node:crypto";
import { spawn, execFile, execFileSync, spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const PLUGIN_DIR = path.dirname(fileURLToPath(import.meta.url));
const APP_DIR = path.join(PLUGIN_DIR, "app");
const BUNDLED_PYTHON = path.join(PLUGIN_DIR, "runtime", "python", "python.exe");
const BUNDLED_RUNTIME_DIR = path.join(PLUGIN_DIR, "runtime", "python");
const BUNDLED_RUNTIME_VERSION = "3.12.10-bleak3.1.0";
const DEFAULT_PORT = 8765;
const LOG_LIMIT = 80;

function defaultDataDir() {
  if (process.env.CHUNFENG_DATA_DIR) return process.env.CHUNFENG_DATA_DIR;
  if (process.platform === "win32") {
    const base = process.env.LOCALAPPDATA || process.env.APPDATA;
    if (base) return path.join(base, "Chunfeng");
  }
  if (process.env.XDG_DATA_HOME) return path.join(process.env.XDG_DATA_HOME, "chunfeng");
  return path.join(process.env.HOME || process.cwd(), ".local", "share", "chunfeng");
}

function readConfig(config = {}) {
  const raw = config && typeof config === "object" ? config : {};
  const bundledApp = fs.existsSync(path.join(APP_DIR, "chunfeng_m5"));
  const projectDir = String(
    raw.projectDir
      || process.env.CHUNFENG_HOME
      || (bundledApp ? APP_DIR : ""),
  ).trim();
  const portRaw = Number(raw.port || process.env.CHUNFENG_PORT || DEFAULT_PORT);
  const port = Number.isInteger(portRaw) && portRaw >= 1 && portRaw <= 65535 ? portRaw : DEFAULT_PORT;
  const device = ["mock", "intiface", "dk-ptpro"].includes(String(raw.device || ""))
    ? String(raw.device)
    : "";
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

function ensureStagedRuntimeFor(cfg, log = () => {}) {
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
    log(`[supervisor] 暂存内置运行库失败：${String(error?.message ?? error)}`);
    return "";
  }
}

function findPython(cfg, stagedPython = "") {
  const home = process.env.USERPROFILE || process.env.HOME || "";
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
      resolve({ ok: false, error: "没有管理令牌（不是本插件启动的服务，或服务版本过旧）" });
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
      env: { ...process.env, ELECTRON_RUN_AS_NODE: "1" },
    });
    return result.status === 0;
  } catch {
    return false;
  }
}

export function apply(ctx, config = {}) {
  const state = {
    child: null,
    managed: false,
    stopping: false,
    disposed: false,
    lastError: "",
    logs: [],
    startedAt: null,
    timedOut: false,
    timer: null,
    consecutiveFailures: 0,
    nextAttemptAt: 0,
    adminToken: "",
    usedPython: "",
  };

  function appendLog(line) {
    const text = String(line ?? "").trimEnd();
    if (!text) return;
    const stamped = `[${new Date().toISOString()}] ${text}`;
    state.logs.push(stamped);
    if (state.logs.length > LOG_LIMIT) state.logs.splice(0, state.logs.length - LOG_LIMIT);
    try {
      const cfg = readConfig(config);
      fs.mkdirSync(cfg.dataDir, { recursive: true });
      fs.appendFileSync(path.join(cfg.dataDir, "dsh-chunfeng-plugin.log"), stamped + "\n", "utf8");
    } catch {}
  }

  function spawnService() {
    if (state.disposed || state.stopping) return null;
    if (state.child && state.child.exitCode === null) return state.child;
    const cfg = readConfig(config);
    if (!cfg.projectDir) {
      state.lastError = "未配置项目目录，且插件包内没有 app/chunfeng_m5";
      appendLog(`[supervisor] ${state.lastError}`);
      return null;
    }
    if (!fs.existsSync(path.join(cfg.projectDir, "chunfeng_m5", "__init__.py"))) {
      state.lastError = `找不到项目目录：${cfg.projectDir}（应包含 chunfeng_m5 子目录）`;
      appendLog(`[supervisor] ${state.lastError}`);
      return null;
    }
    const explicitPython = cfg.python || process.env.CHUNFENG_PYTHON;
    const stagedPython = explicitPython ? "" : ensureStagedRuntimeFor(cfg, appendLog);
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

  async function ensureStarted() {
    const cfg = readConfig(config);
    if (await checkHealth(cfg.port)) return true;
    if (state.child && state.child.exitCode === null) return waitHealthy(cfg.port, 8000);
    state.consecutiveFailures = 0;
    spawnService();
    return waitHealthy(cfg.port, 8000);
  }

  async function stopManaged() {
    const child = state.child;
    if (!child || child.exitCode !== null) {
      state.child = null;
      const cfg = readConfig(config);
      const healthy = await checkHealth(cfg.port);
      return {
        ok: true,
        stopped: false,
        healthy,
        note: healthy ? "服务不是由本插件启动，未强制停止" : "服务本来就没有运行",
      };
    }
    state.stopping = true;
    const pid = child.pid;
    appendLog(`[supervisor] stopping managed pid=${pid}`);
    const cfg = readConfig(config);
    const graceful = await requestGracefulShutdown(cfg.port, state.adminToken);
    if (!graceful.ok) {
      state.stopping = false;
      state.lastError = `未能确认设备已归零，拒绝强制结束：${graceful.error}`;
      appendLog(`[supervisor] ${state.lastError}`);
      return { ok: false, stopped: false, healthy: await checkHealth(cfg.port), error: state.lastError };
    }
    const exitedCleanly = await waitForExit(child, 5000);
    if (!exitedCleanly) {
      appendLog(`[supervisor] pid=${pid} did not exit after graceful shutdown; killing after device confirmation`);
      await killProcessTree(pid);
      await Promise.race([waitForExit(child, 1000), sleep(600)]);
    }
    state.stopping = false;
    if (state.child === child) state.child = null;
    state.adminToken = "";
    return { ok: true, stopped: true, zeroed: true, healthy: await checkHealth(cfg.port) };
  }

  async function supervise() {
    if (state.disposed || state.stopping) return;
    const cfg = readConfig(config);
    if (!cfg.autoStart) return;
    let healthy = false;
    try { healthy = await checkHealth(cfg.port); } catch {}
    if (healthy) {
      state.consecutiveFailures = 0;
      state.lastError = "";
      return;
    }
    if (state.child && state.child.exitCode === null) return;
    if (Date.now() < state.nextAttemptAt) return;
    appendLog("[supervisor] service not healthy; attempting start");
    state.nextAttemptAt = Date.now() + 15000;
    spawnService();
  }

  async function status() {
    const cfg = readConfig(config);
    const healthy = await checkHealth(cfg.port);
    const running = Boolean(state.child && state.child.exitCode === null);
    return {
      healthy,
      managed: Boolean(running && state.managed),
      pid: running ? state.child.pid : null,
      port: cfg.port,
      url: `http://127.0.0.1:${cfg.port}/`,
      projectDir: cfg.projectDir,
      dataDir: cfg.dataDir,
      python: state.usedPython || findPython(cfg),
      share: cfg.share,
      autoStart: cfg.autoStart,
      lastError: state.lastError,
      logs: state.logs.slice(-20),
    };
  }

  const initial = readConfig(config);
  if (initial.autoStart) {
    state.timer = setInterval(() => { void supervise(); }, 15000);
    state.timer.unref?.();
    void supervise();
  }
  appendLog(`[dsh-chunfeng] 托管已注册 port=${initial.port} autoStart=${initial.autoStart} share=${initial.share}`);

  ctx.effect(() => () => {
    state.disposed = true;
    if (state.timer) clearInterval(state.timer);
    const child = state.child;
    if (child && child.exitCode === null) {
      const cfg = readConfig(config);
      const zeroed = requestGracefulShutdownSync(cfg.port, state.adminToken);
      if (zeroed) {
        appendLog("[supervisor] disposed after graceful device-zero shutdown");
        killProcessTreeSync(child.pid);
      } else {
        appendLog("[supervisor] graceful shutdown failed during dispose; leaving child running to avoid unzeroed device");
      }
    }
  });

}

export const name = "dsh-chunfeng";

export const __test = {
  checkHealth,
  findPython,
  readConfig,
  waitHealthy,
  requestGracefulShutdown,
};
