/**
 * 屏幕共看的「眼睛」：复用 dsh-companion 的 DSH 多模态调用链路。
 *
 * 适配自 JYDDWY/dsh-companion 的 src/host/llm.mjs（MIT License）：
 *   - 通过 DSH 的 ctx.get('llm') 调当前已配置的模型/服务商，不另配 API Key；
 *   - 截图经 ctx.get('attachments').saveImage() 作为 user 消息里的 image block；
 *   - 附件服务不可用直接失败，不把空图发给模型；
 *   - 调用结束清理本次写入的附件文件（按 mtime 只删本次新建的）。
 *
 * 这样 Spring 的屏幕共看就能真正用“当前的你”来看屏幕，而不是另起一套视觉模型。
 */
import { stat, unlink } from 'node:fs/promises';

const CALL_IDENTITY = 'surfcore-chunfeng-eyes';

function listProviders(llm) {
  try {
    if (typeof llm?.listProviders !== 'function') return [];
    const raw = llm.listProviders();
    const list = Array.isArray(raw) ? raw : raw && typeof raw === 'object' ? Object.values(raw) : [];
    return list
      .map((item) => {
        if (typeof item === 'string') return { id: item, name: item, meta: item };
        if (item && typeof item === 'object') {
          const id = item.id ?? item.provider ?? item.name;
          if (typeof id === 'string' && id) return { id, name: String(item.name ?? id), meta: item };
        }
        return null;
      })
      .filter(Boolean);
  } catch {
    return [];
  }
}

async function listModels(llm, provider) {
  try {
    if (typeof llm?.listModels !== 'function') return [];
    const raw = await llm.listModels(provider);
    const list = Array.isArray(raw) ? raw : [];
    return list
      .map((item) => {
        if (!item || typeof item !== 'object') return null;
        const id = item.id ?? item.model ?? item.name;
        if (typeof id !== 'string' || !id) return null;
        const modalities = Array.isArray(item.inputModalities)
          ? item.inputModalities.map((m) => String(m))
          : Array.isArray(item.modalities)
            ? item.modalities.map((m) => String(m))
            : [];
        return {
          id,
          name: String(item.name ?? id),
          description: typeof item.description === 'string' ? item.description : '',
          supportsImage: modalities.some((m) => m.toLowerCase().includes('image')),
          modalities,
        };
      })
      .filter(Boolean);
  } catch {
    return [];
  }
}

function currentSelection(ctx) {
  try {
    const selection = ctx.get?.('agentDefaultModel')?.currentSelection?.();
    if (selection && typeof selection.provider === 'string' && typeof selection.model === 'string') {
      return { provider: selection.provider, model: selection.model };
    }
  } catch {}
  return null;
}

/**
 * 选出能看图的 DSH 模型：
 * 当前对话模型（若支持 image）→ 注册表里第一个支持 image 的模型 → 当前模型（硬着头皮试）。
 */
export async function resolveEyesTarget(ctx) {
  const llm = ctx.get?.('llm') ?? ctx.llm;
  const providers = listProviders(llm);
  const current = currentSelection(ctx);
  const catalog = [];
  for (const provider of providers) {
    const models = await listModels(llm, provider.id);
    for (const model of models) {
      catalog.push({ provider: provider.id, providerName: provider.name, providerLocal: isLocalEyesProvider(provider.meta), ...model });
    }
  }
  const providerLocalFor = (providerId) => isLocalEyesProvider(providers.find((p) => p.id === providerId)?.meta);
  const currentEntry = current
    ? catalog.find((item) => item.provider === current.provider && item.id === current.model)
    : null;
  let target = null;
  let source = '';
  if (currentEntry?.supportsImage) {
    target = { provider: current.provider, model: current.model, local: Boolean(currentEntry.providerLocal) };
    source = 'current';
  } else {
    const imageEntry = catalog.find((item) => item.supportsImage);
    if (imageEntry) {
      target = { provider: imageEntry.provider, model: imageEntry.id, local: Boolean(imageEntry.providerLocal) };
      source = 'catalog';
    } else if (current) {
      target = { ...current, local: Boolean(providerLocalFor(current.provider)) };
      source = 'current-unsure';
    }
  }
  return {
    target,
    source,
    current,
    providers: providers.map(({ id, name }) => ({ id, name })),
    imageModels: catalog.filter((item) => item.supportsImage).map((item) => `${item.provider}/${item.id}`),
    totalModels: catalog.length,
  };
}

function isLoopbackEndpoint(value) {
  try {
    const parsed = new URL(String(value || ''));
    const host = parsed.hostname.toLowerCase();
    return parsed.protocol === 'http:' || parsed.protocol === 'https:'
      ? (host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]')
      : false;
  } catch {
    const host = String(value || '').toLowerCase();
    return host === 'localhost' || host === '127.0.0.1' || host === '::1';
  }
}

/**
 * 只有 provider 明确声明本机（local/isLocal），或给出了可验证的回环 endpoint，才按本机免同意。
 * 不能按 provider id 的子串猜测：远程转发叫 local-api / llama-proxy 时同样可能是云端。
 */
export function isLocalEyesProvider(provider) {
  if (!provider || typeof provider !== 'object') return false;
  if (provider.local === true || provider.isLocal === true) return true;
  const candidates = [
    provider.baseURL, provider.baseUrl, provider.endpoint, provider.url,
    provider.apiBase, provider.api_base,
    provider.config?.baseURL, provider.config?.baseUrl, provider.config?.endpoint, provider.config?.url,
  ];
  return candidates.some((value) => typeof value === 'string' && value && isLoopbackEndpoint(value));
}

export function decodeImageDataUrl(dataUrl) {
  const m = /^data:(image\/(?:png|jpeg|webp));base64,(.+)$/i.exec(String(dataUrl || ''));
  if (!m) throw new Error('画面数据不是合法的图片 data URL');
  return { data: Buffer.from(m[2], 'base64'), mediaType: m[1].toLowerCase() };
}

/** 把图片存成 DSH 附件，返回 refs + 清理函数。 */
async function saveImages(ctx, images) {
  const attachments = ctx.get?.('attachments', false) ?? ctx.attachments;
  if (!attachments || typeof attachments.saveImage !== 'function') {
    throw new Error('附件服务不可用：无法把截图交给模型（ctx.attachments 缺失）');
  }
  const startedAt = Date.now();
  const refs = [];
  const cleanupPaths = [];
  for (const [index, image] of images.entries()) {
    const ref = await attachments.saveImage({
      data: image.data,
      mediaType: image.mediaType || 'image/jpeg',
      name: `chunfeng-eyes-${Date.now()}-${index}.jpg`,
    });
    refs.push(ref);
    try {
      const hostPath = typeof attachments.imageHostPath === 'function' ? attachments.imageHostPath(ref) : undefined;
      if (hostPath) cleanupPaths.push(hostPath);
    } catch {}
  }
  const cleanup = async () => {
    for (const file of cleanupPaths) {
      try {
        const st = await stat(file);
        if (st.mtimeMs >= startedAt - 2000) await unlink(file);
      } catch {}
    }
  };
  return { refs, cleanup };
}

/** 流式拼装一次模型调用，兼容 DSH 的事件格式。 */
async function streamText(ctx, { provider, model, content, system, maxTokens = 500, temperature = 0.8, timeoutMs = 90000, reasoningEffort, signal } = {}) {
  const llm = ctx.get?.('llm') ?? ctx.llm;
  if (!llm || typeof llm.stream !== 'function') {
    return { ok: false, message: 'LLM 服务不可用（ctx.llm.stream 缺失）' };
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(new Error(`模型调用超时（${timeoutMs}ms）`)), timeoutMs);
  const onExternalAbort = () => controller.abort(signal?.reason ?? new Error('模型调用已取消'));
  if (signal) {
    if (signal.aborted) onExternalAbort();
    else signal.addEventListener('abort', onExternalAbort, { once: true });
  }
  const options = {
    provider,
    model,
    sessionId: CALL_IDENTITY,
    messages: [{ role: 'user', content }],
    system,
    temperature: Math.min(2, Math.max(0, Number(temperature) || 0.8)),
    signal: controller.signal,
    ...(maxTokens ? { maxTokens } : {}),
    ...(reasoningEffort && reasoningEffort !== 'auto' ? { reasoningEffort } : {}),
  };
  const textByIndex = new Map();
  const sawDelta = new Set();
  let usage = null;
  let finish = null;
  try {
    for await (const chunk of llm.stream(options)) {
      if (!chunk || typeof chunk !== 'object') continue;
      if (chunk.type === 'text-delta' && typeof chunk.text === 'string') {
        const index = Number(chunk.index) || 0;
        textByIndex.set(index, (textByIndex.get(index) ?? '') + chunk.text);
        sawDelta.add(index);
      } else if (chunk.type === 'block-end' && chunk.block) {
        const index = Number(chunk.index) || 0;
        const block = chunk.block;
        if (block.type === 'text' && typeof block.text === 'string' && !sawDelta.has(index)) {
          textByIndex.set(index, block.text);
        }
      } else if (chunk.type === 'usage' && chunk.usage) {
        usage = chunk.usage;
      } else if (chunk.type === 'finish') {
        finish = chunk.reason ?? null;
      }
    }
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onExternalAbort);
    if (controller.signal.aborted) {
      return { ok: false, message: controller.signal.reason?.message || '模型调用已取消' };
    }
    const text = [...textByIndex.entries()].sort((a, b) => a[0] - b[0]).map(([, v]) => v).join('');
    return { ok: true, text, usage, finish, model };
  } catch (error) {
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onExternalAbort);
    return { ok: false, message: String(error?.message ?? error) };
  }
}

/**
 * 让当前 DSH 模型直接看一张图。
 * @param {object} opts { provider, model, system, user, image (data URL), maxTokens, temperature, timeoutMs, signal }
 */
export async function completeWithDshEyes({ ctx, provider, model, system, user, image, maxTokens = 500, temperature = 0.8, timeoutMs = 90000, signal, allowCloud = false, local = false } = {}) {
  if (!ctx) throw new Error('缺少 DSH 宿主上下文，无法看图');
  if (!provider || !model) throw new Error('没有可用的 DSH 视觉模型');
  if (local !== true && allowCloud !== true) {
    throw new Error('当前 DSH 模型在云端，未获得明确同意，拒绝发送画面');
  }
  const decoded = decodeImageDataUrl(image);
  const { refs, cleanup } = await saveImages(ctx, [decoded]);
  try {
    const content = [
      ...refs.map((ref) => ({ type: 'image', attachment: ref })),
      { type: 'text', text: String(user || '') },
    ];
    const result = await streamText(ctx, {
      provider,
      model,
      content,
      system,
      maxTokens,
      temperature,
      timeoutMs,
      signal,
    });
    if (!result.ok) throw new Error(result.message || '识图模型调用失败');
    return { text: result.text || '', usage: result.usage || null, model: result.model || model };
  } finally {
    await cleanup();
  }
}
