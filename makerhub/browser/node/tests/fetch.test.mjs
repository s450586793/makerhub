import assert from "node:assert/strict";
import { test } from "node:test";
import { fetchInPage } from "../fetch.mjs";
import { BridgeFailure } from "../errors.mjs";

const cn = {
  key: "cn",
  web_origin: "https://makerworld.com.cn",
  home_url: "https://makerworld.com.cn/zh",
  allowed_domains: ["makerworld.com.cn", "bambulab.cn"],
};

function fakePage({ evaluateResult, gotoError } = {}) {
  let url = "about:blank";
  const session = {
    on() {},
    off() {},
    detach: async () => {},
    send: async (m) => (m === "Page.getFrameTree" ? { frameTree: { frame: { id: "main" } } } : {}),
  };
  return {
    target: () => ({ createCDPSession: async () => session }),
    goto: async (u) => {
      if (gotoError) throw gotoError;
      url = u;
      return { status: () => 200, headers: () => ({}) };
    },
    url: () => url,
    content: async () => "<html></html>",
    evaluate: async (_fn, opts) => ({
      url: opts.url,
      status_code: 200,
      content_type: "application/json",
      headers: {},
      text: "{}",
      ...evaluateResult,
    }),
  };
}

const deps = (page) => ({ withTemporaryPage: async (_b, _c, cb) => cb(page) });
const ctx = { cookies: async () => [], setCookie: async () => {} };

test("fetches the same-origin url as given (no rewrite) and returns raw response", async () => {
  const r = await fetchInPage({
    context: ctx,
    site: cn,
    timeoutMs: 5000,
    proxyConfigured: false,
    request: { url: "https://makerworld.com.cn/api/v1/user-service/my/message/count", method: "GET", headers: {} },
  }, deps(fakePage()));
  assert.equal(r.url, "https://makerworld.com.cn/api/v1/user-service/my/message/count");
  assert.equal(r.status_code, 200);
});

test("rejects cross-origin api host (would hit CORS)", async () => {
  await assert.rejects(
    fetchInPage({
      context: ctx,
      site: cn,
      timeoutMs: 5000,
      request: { url: "https://api.bambulab.cn/v1/user-service/my/message/count", method: "GET", headers: {} },
    }, deps(fakePage())),
    (e) => e instanceof BridgeFailure && e.code === "browser_error",
  );
});

test("in-page fetch failure maps to proxy_error when proxy configured", async () => {
  await assert.rejects(
    fetchInPage({
      context: ctx,
      site: cn,
      timeoutMs: 5000,
      proxyConfigured: true,
      request: { url: "https://makerworld.com.cn/api/v1/x", method: "GET", headers: {} },
    }, deps(fakePage({ evaluateResult: { transport_error: "network_error" } }))),
    (e) => e instanceof BridgeFailure && e.code === "proxy_error",
  );
});

test("navigation proxy failure maps to proxy_error", async () => {
  await assert.rejects(
    fetchInPage({
      context: ctx,
      site: cn,
      timeoutMs: 5000,
      proxyConfigured: true,
      request: { url: "https://makerworld.com.cn/api/v1/x", method: "GET", headers: {} },
    }, deps(fakePage({ gotoError: new Error("net::ERR_PROXY_CONNECTION_FAILED") }))),
    (e) => e instanceof BridgeFailure && e.code === "proxy_error",
  );
});

test("supports POST with json body and sets application/json content-type", async () => {
  let capturedOpts;
  const page = fakePage();
  page.evaluate = async (_fn, opts) => {
    capturedOpts = opts;
    return { url: opts.url, status_code: 201, content_type: "application/json", headers: {}, text: "{\"ok\":true}" };
  };
  const r = await fetchInPage({
    context: ctx,
    site: cn,
    timeoutMs: 5000,
    request: { url: "https://makerworld.com.cn/api/v1/x", method: "POST", headers: {}, json: { a: 1 } },
  }, deps(page));
  assert.equal(r.status_code, 201);
  assert.equal(capturedOpts.method, "POST");
  assert.equal(capturedOpts.headers["content-type"], "application/json");
  assert.equal(capturedOpts.body, "{\"a\":1}");
});

test("in-page fetch timeout maps to network_error", async () => {
  await assert.rejects(
    fetchInPage({
      context: ctx,
      site: cn,
      timeoutMs: 5000,
      proxyConfigured: true,
      request: { url: "https://makerworld.com.cn/api/v1/x", method: "GET", headers: {} },
    }, deps(fakePage({ evaluateResult: { transport_error: "timeout" } }))),
    (e) => e instanceof BridgeFailure && e.code === "network_error",
  );
});
