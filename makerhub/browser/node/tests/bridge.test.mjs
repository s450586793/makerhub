import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { runBridge } from "../bridge.mjs";
import { BridgeFailure } from "../errors.mjs";

const site = {
  key: "cn",
  web_origin: "https://makerworld.com.cn",
  home_url: "https://makerworld.com.cn/zh",
  login_url: "https://bambulab.cn/zh-cn/sign-in",
  allowed_domains: ["makerworld.com.cn", "bambulab.cn"],
};
const browser = { disconnect: async () => {}, browserContexts: () => [], defaultBrowserContext: () => ({}) };
const base = {
  action: "fetch",
  site,
  proxy_configured: false,
  request: { url: "https://makerworld.com.cn/api/v1/x", method: "GET", headers: {} },
};

test("connect refusal is browser_unavailable", async () => {
  const out = await runBridge(base, {
    connect: async () => { throw new Error("connect ECONNREFUSED 10.0.0.5:9050"); },
  });
  assert.deepEqual([out.ok, out.code, out.detail.stage], [false, "browser_unavailable", "connect"]);
});

test("fetch success returns ok with raw response", async () => {
  const out = await runBridge(base, {
    connect: async () => ({ browser, context: {} }),
    fetchInPage: async () => ({ status_code: 200, url: base.request.url, content_type: "application/json", headers: {}, text: "{}" }),
  });
  assert.equal(out.ok, true);
  assert.equal(out.status_code, 200);
  assert.ok(out.timings);
});

test("typed failures pass through as structured json", async () => {
  const out = await runBridge({ ...base, proxy_configured: true }, {
    connect: async () => ({ browser, context: {} }),
    fetchInPage: async () => { throw new BridgeFailure("proxy_error", { stage: "fetch", reason: "page_fetch_failed" }); },
  });
  assert.deepEqual([out.ok, out.code], [false, "proxy_error"]);
});

test("unknown action is browser_error", async () => {
  const out = await runBridge({ ...base, action: "click" }, {
    connect: async () => ({ browser, context: {} }),
  });
  assert.deepEqual([out.code, out.detail.reason], ["browser_error", "unknown_action"]);
});

test("session_status cloudflare page surfaces cloudflare_challenge", async () => {
  const out = await runBridge({ ...base, action: "session_status" }, {
    connect: async () => ({ browser, context: {} }),
    withTemporaryPage: async (_b, _c, cb) => cb({ goto: async () => ({}), url: () => site.home_url }),
    readAuthenticationState: async () => { throw new BridgeFailure("cloudflare_challenge", { stage: "action", reason: "cf" }); },
  });
  assert.equal(out.code, "cloudflare_challenge");
});

test("open_login uses visible page and routes to login_url or home_url based on cookie", async () => {
  const visited = [];
  const makePage = () => ({
    goto: async (url) => { visited.push(url); },
    url: () => visited[visited.length - 1],
  });
  const outNoCookie = await runBridge({ ...base, action: "open_login" }, {
    connect: async () => ({
      browser,
      context: { pages: async () => [makePage()], cookies: async () => [] },
    }),
  });
  assert.deepEqual([outNoCookie.ok, outNoCookie.current_url], [true, site.login_url]);

  const now = Date.now() / 1000;
  const outWithCookie = await runBridge({ ...base, action: "open_login" }, {
    connect: async () => ({
      browser,
      context: {
        pages: async () => [],
        newPage: async () => makePage(),
        cookies: async () => [{ name: "token", value: "tok", domain: ".makerworld.com.cn", expires: now + 60 }],
      },
    }),
  });
  assert.deepEqual([outWithCookie.ok, outWithCookie.current_url], [true, site.home_url]);
});

test("cli invalid stdin json exits 1 with structured invalid_input error", () => {
  const bridgePath = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "bridge.mjs");
  const res = spawnSync(process.execPath, [bridgePath], { input: "{not-json", encoding: "utf8" });
  assert.equal(res.status, 1);
  const parsed = JSON.parse(res.stdout);
  assert.deepEqual(parsed, {
    ok: false,
    code: "browser_error",
    detail: { stage: "action", reason: "invalid_input" },
  });
});
