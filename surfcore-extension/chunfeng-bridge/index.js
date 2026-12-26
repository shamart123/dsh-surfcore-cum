/**
 * chunfeng-bridge：SurfCore 侧只读桥扩展（默认 enabled:false）。
 *
 * 作用只有一个：把 SurfCore 当前角色的人设卡与记忆卡 prompt/snapshot 定期写成
 * 一个本机只读快照文件，供春风应用通过自己的插件/设置接口读取。它不修改
 * SurfCore 的提示词注入、角色、记忆卡或对话流程，也不会把春风数据写回 SurfCore。
 *
 * 快照默认位置：~/.dsh/surfcore/pet/chunfeng-bridge.json
 * 可用环境变量定向：
 *   CHUNFENG_SURFCORE_SNAPSHOT=/absolute/path/chunfeng-bridge.json
 *   CHUNFENG_BRIDGE_DIR=/absolute/path
 *   CHUNFENG_BRIDGE_INTERVAL_MS=15000
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { resolvePersonaFile } from '../../lib/persona.js';
import { memoryCardPromptBlock, memoryCardSnapshot } from '../../lib/memory-card.js';

const SNAPSHOT_PATH =
  process.env.CHUNFENG_SURFCORE_SNAPSHOT ||
  path.join(process.env.CHUNFENG_BRIDGE_DIR || path.join(os.homedir(), '.dsh', 'surfcore', 'pet'), 'chunfeng-bridge.json');
const INTERVAL_MS = Math.max(3000, Number(process.env.CHUNFENG_BRIDGE_INTERVAL_MS || 15000));
const MAX_PERSONA_CHARS = 24000;
const MAX_MEMORY_PROMPT_CHARS = 12000;

let timer = null;
let last = null;

function safeText(value, max) {
  const text = typeof value === 'string' ? value.trim() : '';
  return text.length > max ? text.slice(0, max) : text;
}

function personaNameOf(file, text) {
  const heading = String(text || '').split(/\r?\n/).map((line) => line.trim()).find((line) => line.startsWith('#'));
  if (heading) return heading.replace(/^#+\s*/, '').slice(0, 24);
  const base = path.basename(file || '', path.extname(file || ''));
  return base || 'SurfCore 当前角色';
}

function buildSnapshot(reason = 'timer') {
  let personaFile = '';
  let personaText = '';
  let memoryPrompt = '';
  let memoryCard = {};
  let warning = '';
  try {
    personaFile = String(resolvePersonaFile() || '');
    if (personaFile && fs.existsSync(personaFile)) {
      personaText = safeText(fs.readFileSync(personaFile, 'utf8'), MAX_PERSONA_CHARS);
    } else {
      warning = 'SurfCore 当前没有人设文件';
    }
  } catch (error) {
    warning = '读取人设文件失败: ' + String(error?.message ?? error);
  }
  try {
    memoryPrompt = safeText(memoryCardPromptBlock('qq'), MAX_MEMORY_PROMPT_CHARS);
  } catch (error) {
    warning += (warning ? '；' : '') + '读取记忆卡 prompt 失败: ' + String(error?.message ?? error);
  }
  try {
    const raw = memoryCardSnapshot();
    memoryCard = raw && typeof raw === 'object' ? raw : {};
  } catch (error) {
    memoryCard = {};
    warning += (warning ? '；' : '') + '读取记忆卡快照失败: ' + String(error?.message ?? error);
  }
  const snapshot = {
    version: 1,
    ok: Boolean(personaText),
    at: Date.now(),
    reason,
    personaName: personaNameOf(personaFile, personaText),
    personaFile,
    persona: personaText,
    memoryPrompt,
    memoryCard,
    warning: warning || undefined,
  };
  fs.mkdirSync(path.dirname(SNAPSHOT_PATH), { recursive: true });
  const tmp = SNAPSHOT_PATH + '.tmp-' + process.pid + '-' + Date.now();
  fs.writeFileSync(tmp, JSON.stringify(snapshot, null, 2), 'utf8');
  try {
    fs.renameSync(tmp, SNAPSHOT_PATH);
  } catch {
    try { fs.rmSync(SNAPSHOT_PATH, { force: true }); } catch { /* 忽略 */ }
    fs.renameSync(tmp, SNAPSHOT_PATH);
  }
  last = snapshot;
  return snapshot;
}

function readSnapshot() {
  try {
    return JSON.parse(fs.readFileSync(SNAPSHOT_PATH, 'utf8'));
  } catch {
    return last;
  }
}

function sendJson(res, status, payload) {
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
  });
  res.end(JSON.stringify(payload));
}

export async function activate(api) {
  const refresh = (reason) => {
    try {
      const snapshot = buildSnapshot(reason);
      api?.log?.(`[chunfeng-bridge] 已写入只读快照：${SNAPSHOT_PATH}（reason=${reason}，persona=${snapshot.persona ? 'yes' : 'no'}，memoryPrompt=${snapshot.memoryPrompt ? 'yes' : 'no'}）`);
      return snapshot;
    } catch (error) {
      api?.log?.('[chunfeng-bridge] 写入快照失败：' + String(error?.message ?? error));
      return null;
    }
  };

  refresh('activate');
  timer = setInterval(() => refresh('timer'), INTERVAL_MS);
  if (typeof timer.unref === 'function') timer.unref();

  api.registerRoute('GET', '/chunfeng-bridge/current', (req, res) => {
    const snapshot = readSnapshot();
    if (!snapshot) {
      sendJson(res, 404, { ok: false, error: '还没有快照，请确认扩展已激活且人设文件存在' });
      return;
    }
    sendJson(res, 200, snapshot);
  });

  api.registerRoute('GET', '/chunfeng-bridge/health', (req, res) => {
    const snapshot = readSnapshot();
    sendJson(res, 200, {
      ok: true,
      snapshotPath: SNAPSHOT_PATH,
      intervalMs: INTERVAL_MS,
      hasSnapshot: Boolean(snapshot),
      snapshotAt: snapshot?.at ?? null,
      hasPersona: Boolean(snapshot?.persona),
      hasMemoryPrompt: Boolean(snapshot?.memoryPrompt),
      warning: snapshot?.warning ?? null,
    });
  });

  api.registerRoute('POST', '/chunfeng-bridge/refresh', (req, res) => {
    const snapshot = refresh('manual');
    if (!snapshot) {
      sendJson(res, 500, { ok: false, error: '刷新快照失败' });
      return;
    }
    sendJson(res, 200, { ok: true, at: snapshot.at, personaName: snapshot.personaName, warning: snapshot.warning ?? null });
  });

  api.onDispose?.(() => {
    if (timer) clearInterval(timer);
    timer = null;
    api?.log?.('[chunfeng-bridge] 已卸载，停止刷新只读快照');
  });
  api?.log?.('[chunfeng-bridge] 已启用：只读输出 SurfCore 当前人设与记忆卡，不修改 SurfCore 对话流程');
}
