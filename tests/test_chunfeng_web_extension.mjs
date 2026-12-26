// 独立验证 SurfCore 的 chunfeng-web 扩展：不依赖正在运行的 DSH，直接使用临时端口和临时 DB。
// 用法：node tests/test_chunfeng_web_extension.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import net from "node:net";
import { fileURLToPath, pathToFileURL } from "node:url";
import { spawnSync } from "node:child_process";

const here = path.dirname(fileURLToPath(import.meta.url));
const projectDir = path.join(here, "..");
const extensionPath = path.join(
  projectDir, "surfcore-extension", "surfcore-chunfeng-carrier", "plugins", "surfcore",
  "extensions", "chunfeng-web", "index.js",
);

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const port = server.address().port;
      server.close(() => resolve(port));
    });
  });
}

function makeResponse() {
  return {
    statusCode: 0,
    body: "",
    writeHead(status) { this.statusCode = status; },
    end(chunk = "") { this.body += String(chunk); },
  };
}

const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "chunfeng-ext-test-"));
const dataDir = path.join(tempRoot, "ext-data");
const dbPath = path.join(dataDir, "chunfeng.db");
const port = await freePort();
const routes = new Map();
const disposers = [];
let config = {
  projectDir,
  port,
  python: "",
  autoStart: false,
  dataDir,
  device: "mock",
};
const logs = [];
const api = {
  id: "chunfeng-web",
  dataDir,
  paths: {
    pluginRoot: path.join(projectDir, "surfcore-extension", "surfcore-chunfeng-carrier", "plugins", "surfcore"),
  },
  config: { get: () => config, set: (value) => { config = value; } },
  log: (...args) => logs.push(args.join(" ")),
  registerRoute(method, routePath, handler) { routes.set(`${method.toUpperCase()} ${routePath}`, handler); },
  onDispose(fn) { disposers.push(fn); },
};

const mod = await import(pathToFileURL(extensionPath).href + `?t=${Date.now()}`);
if (process.platform === "win32") {
  const bundledPython = path.join(path.dirname(extensionPath), "runtime", "python", "python.exe");
  assert.ok(fs.existsSync(bundledPython), "bundled portable Python should exist");
  const probe = spawnSync(bundledPython, ["-c", "import sys; from bleak import BleakScanner; print(sys.version.split()[0], BleakScanner.__name__)"], {
    encoding: "utf8",
    windowsHide: true,
  });
  assert.equal(probe.status, 0, probe.stderr || "bundled Python should import bleak");
}
await mod.activate(api);
assert.ok(routes.has("GET /status"));
assert.ok(routes.has("POST /start"));
assert.ok(routes.has("POST /stop"));
assert.ok(routes.has("POST /restart"));

async function call(method, routePath) {
  const route = routes.get(`${method} ${routePath}`);
  assert.ok(route, `missing route ${method} ${routePath}`);
  const res = makeResponse();
  await route({ method, url: routePath }, res);
  return { status: res.statusCode, json: JSON.parse(res.body) };
}

try {
  const initial = await call("GET", "/status");
  assert.equal(initial.status, 200);
  assert.equal(initial.json.healthy, false);

  const started = await call("POST", "/start");
  assert.equal(started.status, 200, started.json.error || "");
  assert.equal(started.json.healthy, true, JSON.stringify(started.json));
  assert.equal(started.json.managed, true);
  assert.equal(started.json.share, false);
  assert.ok(started.json.pid > 0);
  assert.ok(fs.existsSync(dbPath), "data dir should hold the SQLite database");

  const running = await call("GET", "/status");
  assert.equal(running.json.healthy, true);
  assert.equal(running.json.managed, true);

  const stopped = await call("POST", "/stop");
  assert.equal(stopped.status, 200);
  assert.equal(stopped.json.stopped, true);
  assert.equal(stopped.json.zeroed, true);
  assert.equal(stopped.json.healthy, false);

  const afterStop = await call("GET", "/status");
  assert.equal(afterStop.json.healthy, false);
  assert.equal(afterStop.json.managed, false);
  console.log("chunfeng-web extension test ok: portable config + share default off + graceful stop + health check");
} finally {
  for (const fn of disposers.reverse()) {
    try { fn(); } catch {}
  }
  for (const suffix of ["", "-wal", "-shm"]) {
    try { fs.rmSync(dbPath + suffix, { force: true }); } catch {}
  }
  try { fs.rmSync(tempRoot, { recursive: true, force: true }); } catch {}
}
