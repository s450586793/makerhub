import { BridgeFailure, classifyError } from "./errors.mjs";
import {
  cleanCookie,
  cleanFetchHeaders,
  headersWithBrowserAuth,
  headerValue,
  hostnameMatchesDomains,
  isAllowedUrl,
  isCloudflareResponse,
  safeResponseHeaders,
} from "./site.mjs";

const MAX_RESPONSE_BYTES = 24 * 1024 * 1024;

function positiveMilliseconds(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? Math.floor(number) : fallback;
}

function wrapStageError(error, stage, proxyConfigured) {
  if (error instanceof BridgeFailure) return error;
  const classified = classifyError(error, { stage, proxyConfigured });
  return new BridgeFailure(classified.code, classified.detail);
}

export async function fetchInPage(input, deps) {
  const {
    browser,
    context,
    site,
    request,
    cookies,
    timeoutMs,
    totalTimeoutMs,
    maxResponseBytes,
    proxyConfigured = false,
  } = input;
  const { withTemporaryPage } = deps;

  const rawTargetUrl = String(request?.url || "");
  let parsedTarget;
  try {
    parsedTarget = new URL(rawTargetUrl);
  } catch {
    throw new BridgeFailure("browser_error", { stage: "fetch", reason: "target_not_allowed" });
  }
  parsedTarget.hash = "";
  const targetUrl = parsedTarget.href;

  if (!isAllowedUrl(targetUrl, site) || parsedTarget.origin !== site?.web_origin) {
    throw new BridgeFailure("browser_error", { stage: "fetch", reason: "target_not_allowed" });
  }

  const method = String(request?.method || "GET").trim().toUpperCase();
  if (method !== "GET" && method !== "POST") {
    throw new BridgeFailure("browser_error", { stage: "fetch", reason: "unsupported_method" });
  }

  const businessUrl = String(site?.home_url || "");
  if (!isAllowedUrl(businessUrl, site)) {
    throw new BridgeFailure("browser_error", { stage: "navigate", reason: "home_url_not_allowed" });
  }

  const requestTimeout = positiveMilliseconds(timeoutMs, 30000);
  const deadline = performance.now() + positiveMilliseconds(totalTimeoutMs, requestTimeout + 10000);
  const maxBytes = Math.min(MAX_RESPONSE_BYTES, positiveMilliseconds(maxResponseBytes, MAX_RESPONSE_BYTES));
  const domains = Array.isArray(site?.allowed_domains) ? site.allowed_domains : [];

  const remaining = () => {
    const milliseconds = Math.floor(deadline - performance.now());
    if (milliseconds <= 0) {
      throw new BridgeFailure("network_error", { stage: "fetch", reason: "browser fetch timed out" });
    }
    return milliseconds;
  };

  const withinBudget = async (operation, limit = remaining()) => {
    let timer;
    const milliseconds = Math.min(limit, remaining());
    try {
      return await Promise.race([
        Promise.resolve().then(operation),
        new Promise((_resolve, reject) => {
          timer = setTimeout(
            () => reject(new BridgeFailure("network_error", { stage: "fetch", reason: "browser fetch timed out" })),
            milliseconds,
          );
        }),
      ]);
    } finally {
      clearTimeout(timer);
    }
  };

  const allowedCookies = (Array.isArray(cookies) ? cookies : []).map(cleanCookie).filter((cookie) => {
    if (!cookie) return false;
    return cookie.domain
      ? hostnameMatchesDomains(cookie.domain, domains)
      : isAllowedUrl(cookie.url, site);
  });
  if (allowedCookies.length) {
    await withinBudget(() => context.setCookie(...allowedCookies));
  }

  let releaseSession = async () => {};
  return await withTemporaryPage(browser, context, async (page) => {
    const session = await withinBudget(() => page.target().createCDPSession());
    let mainFrameId = "";
    let requestActive = false;
    let blockedRequest = false;
    let interceptionError = false;
    let challengeHint;
    const fetchIds = new Set();
    const networkIds = new Set();
    const interceptionTasks = new Set();

    const onRequestPaused = (event) => {
      const task = (async () => {
        const apiChain = requestActive && (
          event.request.url === targetUrl
          || fetchIds.has(event.redirectedRequestId)
          || (event.networkId && networkIds.has(event.networkId))
        );
        if (apiChain) {
          fetchIds.add(event.requestId);
          if (event.networkId) networkIds.add(event.networkId);
        }
        const mainNavigation = event.resourceType === "Document" && event.frameId === mainFrameId;
        const managedFetch = requestActive && ["Fetch", "XHR"].includes(event.resourceType);
        const redirectLocation = (event.responseHeaders || [])
          .find((header) => header.name.toLowerCase() === "location")?.value;
        const invalidRedirect = redirectLocation && Number(event.responseStatusCode) >= 300
          && Number(event.responseStatusCode) < 400
          && !isAllowedUrl(new URL(redirectLocation, event.request.url).href, site);
        if ((apiChain || mainNavigation || managedFetch) && (
          !isAllowedUrl(event.request.url, site) || invalidRedirect
        )) {
          // 外域遥测仍然拦截，但不能把无关的后台请求当作目标接口重定向失败。
          if (apiChain || mainNavigation) blockedRequest = true;
          await session.send("Fetch.failRequest", { requestId: event.requestId, errorReason: "BlockedByClient" });
          return;
        }
        if (apiChain && event.responseStatusCode) {
          const responseHeaders = Object.fromEntries(
            (event.responseHeaders || []).map(({ name, value }) => [name, value]),
          );
          const hint = {
            status_code: event.responseStatusCode,
            url: event.request.url,
            content_type: headerValue(responseHeaders, "content-type"),
            headers: safeResponseHeaders(responseHeaders),
            text: "",
          };
          // CORS 可阻止页面读取 CF 的正文；只以明确的响应标头识别验证，不旁路读取业务数据。
          if (isCloudflareResponse(hint)) challengeHint = hint;
        }
        await session.send("Fetch.continueRequest", { requestId: event.requestId });
      })();
      interceptionTasks.add(task);
      void task.catch(() => { interceptionError = true; }).finally(() => interceptionTasks.delete(task));
    };

    const assertAllowedPage = (stage) => {
      if (blockedRequest || !isAllowedUrl(page.url(), site)) {
        throw new BridgeFailure("browser_error", { stage, reason: "redirected_outside_allowed_domains" });
      }
      if (interceptionError) {
        throw new BridgeFailure("browser_error", { stage, reason: "request_interception_failed" });
      }
    };

    const navigate = async (url) => {
      try {
        await withinBudget(() => page.goto(url, {
          waitUntil: "domcontentloaded",
          timeout: Math.min(requestTimeout, remaining()),
        }));
      } catch (error) {
        throw wrapStageError(error, "navigate", proxyConfigured);
      }
      assertAllowedPage("navigate");
    };

    const fetchOnce = async () => {
      assertAllowedPage("fetch");
      const profileCookies = (await withinBudget(() => context.cookies())).filter((cookie) => (
        hostnameMatchesDomains(String(cookie?.domain || ""), domains)
      ));
      const requestHeaders = headersWithBrowserAuth(cleanFetchHeaders(request?.headers), profileCookies, targetUrl);
      // Origin、Referer 和 Cookie 由浏览器自身生成，不能让调用者覆盖浏览器的来源语义。
      for (const name of Object.keys(requestHeaders)) {
        if (["origin", "referer", "cookie", "host"].includes(name.toLowerCase())) delete requestHeaders[name];
      }
      let bodyText;
      if (method === "POST" && request?.json !== undefined) {
        bodyText = JSON.stringify(request.json);
        requestHeaders["content-type"] = "application/json";
      }

      requestActive = true;
      challengeHint = undefined;
      let result;
      try {
        result = await withinBudget(() => page.evaluate(async (options) => {
          const controller = new AbortController();
          const timer = setTimeout(() => controller.abort(), options.timeoutMs);
          try {
            if (location.origin !== options.pageOrigin) return { transport_error: "page_changed" };
            const init = {
              method: options.method,
              headers: options.headers,
              credentials: "include",
              cache: "no-store",
              redirect: "follow",
              signal: controller.signal,
            };
            if (options.body !== undefined) init.body = options.body;
            const response = await fetch(options.url, init);
            if (Number(response.headers.get("content-length")) > options.maxBytes) {
              await response.body?.cancel();
              return { transport_error: "body_too_large" };
            }
            const reader = response.body?.getReader();
            const decoder = new TextDecoder();
            const chunks = [];
            let size = 0;
            if (reader) {
              while (true) {
                const { done, value } = await reader.read();
                if (done) break;
                size += value.byteLength;
                if (size > options.maxBytes) {
                  await reader.cancel();
                  return { transport_error: "body_too_large" };
                }
                chunks.push(decoder.decode(value, { stream: true }));
              }
              chunks.push(decoder.decode());
            }
            const responseHeaders = {};
            for (const name of ["content-type", "retry-after", "location", "cf-mitigated"]) {
              const value = response.headers.get(name);
              if (value) responseHeaders[name] = value;
            }
            return {
              status_code: response.status,
              url: response.url,
              content_type: response.headers.get("content-type") || "",
              headers: responseHeaders,
              text: chunks.join(""),
            };
          } catch {
            return { transport_error: controller.signal.aborted ? "timeout" : "network_error" };
          } finally {
            clearTimeout(timer);
          }
        }, {
          url: targetUrl,
          method,
          headers: requestHeaders,
          body: bodyText,
          pageOrigin: new URL(page.url()).origin,
          timeoutMs: Math.min(requestTimeout, remaining()),
          maxBytes,
        }));
      } catch (error) {
        throw wrapStageError(error, "fetch", proxyConfigured);
      } finally {
        requestActive = false;
      }

      assertAllowedPage("fetch");
      if (result.transport_error === "network_error" && challengeHint) return challengeHint;
      if (result.transport_error === "body_too_large") {
        throw new BridgeFailure("browser_error", { stage: "fetch", reason: "response_body_too_large" });
      }
      if (result.transport_error === "timeout") {
        throw new BridgeFailure("network_error", { stage: "fetch", reason: "browser fetch timed out" });
      }
      if (result.transport_error) {
        const classified = classifyError(new Error("page_fetch_failed"), { stage: "fetch", proxyConfigured });
        throw new BridgeFailure(classified.code, classified.detail);
      }
      if (!isAllowedUrl(result.url, site)) {
        throw new BridgeFailure("browser_error", { stage: "fetch", reason: "redirected_outside_allowed_domains" });
      }
      return {
        status_code: result.status_code,
        url: result.url,
        content_type: result.content_type || "",
        headers: safeResponseHeaders(result.headers),
        text: result.text || "",
      };
    };

    session.on("Fetch.requestPaused", onRequestPaused);
    // 标签先关闭，最后再释放拦截器，避免超时关闭过程中出现不受检查的重定向窗口。
    releaseSession = async () => {
      session.off("Fetch.requestPaused", onRequestPaused);
      await Promise.allSettled([...interceptionTasks]);
      await session.send("Fetch.disable").catch(() => undefined);
      await session.detach().catch(() => undefined);
    };

    await withinBudget(() => session.send("Page.enable"));
    ({ frameTree: { frame: { id: mainFrameId } } } = await withinBudget(() => session.send("Page.getFrameTree")));
    await withinBudget(() => session.send("Fetch.enable", {
      patterns: ["Document", "Fetch", "XHR"].flatMap((resourceType) => (
        ["Request", "Response"].map((requestStage) => ({ urlPattern: "*", resourceType, requestStage }))
      )),
    }));

    await navigate(businessUrl);
    return await fetchOnce();
  }).finally(() => releaseSession());
}
