import { mkdir, readFile, rename, unlink, writeFile } from "node:fs/promises";
import path from "node:path";

const automationTargetRegistries = new WeakMap();

export async function saveAutomationTargets(registry) {
  const serialized = JSON.stringify([...registry.ids]);
  if (serialized === registry.saved) return;
  const temporaryPath = `${registry.path}.${process.pid}.tmp`;
  try {
    await mkdir(path.dirname(registry.path), { recursive: true });
    await writeFile(temporaryPath, serialized, { mode: 0o600 });
    await rename(temporaryPath, registry.path);
    registry.saved = serialized;
  } catch {
    throw new Error("automation target registry could not be saved");
  } finally {
    await unlink(temporaryPath).catch(() => undefined);
  }
}

export async function cleanupStaleAutomationTargets(browser, context, registryPath) {
  automationTargetRegistries.delete(browser);
  if (!registryPath) return;
  const registry = { path: registryPath, ids: new Set(), saved: "" };
  try {
    registry.saved = await readFile(registryPath, "utf8");
    const ids = JSON.parse(registry.saved);
    if (!Array.isArray(ids) || ids.some((id) => typeof id !== "string" || !id || id.length > 128)) {
      throw new Error("invalid registry");
    }
    registry.ids = new Set(ids);
  } catch (error) {
    if (error?.code !== "ENOENT") throw new Error("automation target registry could not be read");
  }
  const client = await browser.target().createCDPSession();
  try {
    // 新版 Chrome 为默认上下文返回 ID，Puppeteer 的默认 context.id 仍可能为空。
    const { defaultBrowserContextId = "", browserContextIds = [] } = context.id
      ? {}
      : await client.send("Target.getBrowserContexts");
    const contextId = String(context.id || defaultBrowserContextId || "");
    const { targetInfos = [] } = await client.send("Target.getTargets");
    const remaining = new Set();
    for (const targetInfo of targetInfos) {
      const targetContextId = String(targetInfo.browserContextId || "");
      const belongsToContext = contextId
        ? targetContextId === contextId
        : !browserContextIds.includes(targetContextId);
      if (
        targetInfo.type !== "page"
        || !belongsToContext
        || (!registry.ids.has(targetInfo.targetId)
          && !String(targetInfo.url || "").startsWith("about:blank#makerhub-"))
      ) continue;
      const closed = await client.send("Target.closeTarget", { targetId: targetInfo.targetId }).catch(() => ({ success: false }));
      if (closed.success === false) remaining.add(targetInfo.targetId);
    }
    registry.ids = remaining;
    await saveAutomationTargets(registry);
    if (remaining.size) throw new Error("stale automation targets could not be closed");
    automationTargetRegistries.set(browser, registry);
  } finally {
    await client.detach().catch(() => undefined);
  }
}

export async function withTemporaryTarget(browser, context, { hidden }, callback) {
  const registry = automationTargetRegistries.get(browser);
  if (!hidden && !registry) throw new Error("automation target registry is required for a visible page");
  const client = await browser.target().createCDPSession();
  const markerUrl = `about:blank#makerhub-${process.pid}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  let targetId = "";
  try {
    const targetOptions = {
      url: markerUrl,
      browserContextId: context.id || undefined,
      background: true,
    };
    if (hidden) targetOptions.hidden = true;
    ({ targetId } = await client.send("Target.createTarget", targetOptions));
    // 可见标签不会随 CDP 断开而销毁，先记录归属再导航，便于下次清理中断遗留。
    if (!hidden) {
      registry.ids.add(targetId);
      await saveAutomationTargets(registry);
    }
    const target = await browser.waitForTarget(
      (candidate) => candidate.url() === markerUrl && candidate.browserContext() === context,
      { timeout: 15000 },
    );
    return await callback(target);
  } finally {
    if (targetId) {
      const closed = await client.send("Target.closeTarget", { targetId }).catch(() => ({ success: false }));
      if (!hidden && closed.success !== false) {
        registry.ids.delete(targetId);
        await saveAutomationTargets(registry).catch(() => undefined);
      }
    }
    await client.detach().catch(() => undefined);
  }
}

export async function withTemporaryPage(browser, context, callback) {
  return await withTemporaryTarget(browser, context, { hidden: false }, async (target) => {
    const page = await target.page();
    if (!page) throw new Error("temporary browser target did not expose a page");
    return await callback(page);
  });
}
