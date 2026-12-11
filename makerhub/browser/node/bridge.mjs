import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { BridgeFailure, classifyError } from "./errors.mjs";
import { fetchInPage as defaultFetchInPage } from "./fetch.mjs";
import {
  hasSessionCookie,
  readAuthenticationState as defaultReadAuthenticationState,
} from "./login.mjs";
import { isAllowedUrl, isCloudflareResponse } from "./site.mjs";
import {
  cleanupStaleAutomationTargets,
  withTemporaryPage as defaultWithTemporaryPage,
} from "./targets.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT_DIR = path.resolve(__dirname, "..", "..", "..");

function positiveMilliseconds(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? Math.floor(number) : fallback;
}

function loadPuppeteer() {
  const requireFromWebui = createRequire(path.join(ROOT_DIR, "webui", "node_modules", "package.json"));
  return requireFromWebui("puppeteer-core");
}

function authHeaders(token) {
  if (!token) throw new Error("auth_token is required");
  return { Authorization: `Bearer ${token}` };
}

async function resolveWebSocketEndpoint(cdpUrl, headers) {
  const response = await fetch(`${String(cdpUrl || "").replace(/\/$/, "")}/json/version`, { headers });
  if (!response.ok) {
    throw new Error(`CDP endpoint returned HTTP ${response.status}`);
  }
  const payload = await response.json();
  if (!payload?.webSocketDebuggerUrl) {
    throw new Error("CDP endpoint did not return webSocketDebuggerUrl");
  }
  return payload.webSocketDebuggerUrl;
}

async function defaultConnect(input) {
  const cdpUrl = String(input?.cdp_url || "").trim();
  if (!cdpUrl) throw new Error("cdp_url is required");
  const headers = authHeaders(String(input?.auth_token || "").trim());
  const browserWSEndpoint = await resolveWebSocketEndpoint(cdpUrl, headers);
  const puppeteer = loadPuppeteer();
  const browser = await puppeteer.connect({
    browserWSEndpoint,
    headers,
    defaultViewport: null,
    protocolTimeout: Math.max(positiveMilliseconds(input?.navigation_timeout_ms, 30000), 15000),
  });
  try {
    const contexts = browser.browserContexts();
    const context = contexts[0] || browser.defaultBrowserContext();
    await cleanupStaleAutomationTargets(browser, context, input?.targets_path || input?.automation_targets_path);
    return { browser, context };
  } catch (error) {
    await browser.disconnect().catch(() => undefined);
    throw error;
  }
}

export async function runBridge(input, deps = {}) {
  const {
    connect = defaultConnect,
    withTemporaryPage = defaultWithTemporaryPage,
    fetchInPage = defaultFetchInPage,
    readAuthenticationState = defaultReadAuthenticationState,
  } = deps;

  const bridgeStarted = performance.now();
  let connectedAt = bridgeStarted;
  let browser;
  let stage = "connect";
  const proxyConfigured = Boolean(input?.proxy_configured);
  let output;

  try {
    const connection = await connect(input);
    browser = connection.browser;
    const context = connection.context;
    connectedAt = performance.now();
    stage = "action";

    const site = input?.site;
    const action = input?.action;
    let result;

    if (action === "fetch") {
      stage = "fetch";
      result = await fetchInPage({
        browser,
        context,
        site,
        request: input.request,
        cookies: input.cookies,
        timeoutMs: input.timeout_ms,
        totalTimeoutMs: input.total_timeout_ms,
        maxResponseBytes: input.max_response_bytes,
        proxyConfigured,
      }, { withTemporaryPage });
    } else if (action === "session_status") {
      const homeUrl = String(site?.home_url || "");
      if (!isAllowedUrl(homeUrl, site)) {
        throw new BridgeFailure("browser_error", { stage: "navigate", reason: "home_url_not_allowed" });
      }
      result = await withTemporaryPage(browser, context, async (page) => {
        stage = "navigate";
        const response = await page.goto(homeUrl, {
          waitUntil: "domcontentloaded",
          timeout: positiveMilliseconds(input?.navigation_timeout_ms, 30000),
        });
        if (response && isCloudflareResponse({
          status_code: response.status?.(),
          content_type: response.headers?.()["content-type"] || "",
          headers: response.headers?.() || {},
          text: "",
        })) {
          throw new BridgeFailure("cloudflare_challenge", { stage: "action", reason: "cloudflare_challenge" });
        }
        stage = "action";
        return await readAuthenticationState(context, page, site);
      });
    } else if (action === "open_login") {
      const pages = await context.pages();
      const page = pages[0] || await context.newPage();
      const cookies = await context.cookies();
      const targetUrl = hasSessionCookie(cookies, site)
        ? String(site?.home_url || "")
        : String(site?.login_url || "");
      if (!isAllowedUrl(targetUrl, site)) {
        throw new BridgeFailure("browser_error", { stage: "navigate", reason: "target_not_allowed" });
      }
      stage = "navigate";
      await page.goto(targetUrl, {
        waitUntil: "domcontentloaded",
        timeout: positiveMilliseconds(input?.navigation_timeout_ms, 30000),
      });
      stage = "action";
      result = { current_url: page.url() };
    } else if (action === "export_cookies") {
      stage = "action";
      result = {};
    } else {
      throw new BridgeFailure("browser_error", { stage: "action", reason: "unknown_action" });
    }

    let exportedCookies;
    let userAgent = "";
    try {
      exportedCookies = await context.cookies();
      const pages = await context.pages();
      const activePage = pages[0];
      if (activePage) {
        userAgent = String((await activePage.evaluate(() => navigator.userAgent)) || "");
      }
    } catch {
      exportedCookies = undefined;
    }

    output = {
      ok: true,
      ...result,
      ...(Array.isArray(exportedCookies) ? { cookies: exportedCookies } : {}),
      ...(userAgent ? { user_agent: userAgent } : {}),
    };
  } catch (error) {
    output = { ok: false, ...classifyError(error, { stage, proxyConfigured }) };
  } finally {
    const operationFinished = performance.now();
    if (browser) {
      await browser.disconnect().catch(() => undefined);
    }
    const finished = performance.now();
    output.timings = {
      connect_ms: connectedAt - bridgeStarted,
      operation_ms: operationFinished - connectedAt,
      cleanup_ms: finished - operationFinished,
      bridge_ms: finished - bridgeStarted,
    };
  }

  return output;
}

async function readStdinJson() {
  const chunks = [];
  for await (const chunk of process.stdin) {
    chunks.push(chunk);
  }
  const text = Buffer.concat(chunks).toString("utf8").trim();
  return text ? JSON.parse(text) : {};
}

async function main() {
  let input;
  try {
    input = await readStdinJson();
  } catch {
    process.stdout.write(JSON.stringify({
      ok: false,
      code: "browser_error",
      detail: { stage: "action", reason: "invalid_input" },
    }));
    process.exitCode = 1;
    return;
  }
  const out = await runBridge(input);
  process.stdout.write(JSON.stringify(out));
  process.exitCode = 0;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  void main();
}
