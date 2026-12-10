import assert from "node:assert/strict";
import { test } from "node:test";
import { BridgeFailure, classifyError } from "../errors.mjs";

test("proxy navigation errors map to proxy_error", () => {
  for (const m of ["net::ERR_PROXY_CONNECTION_FAILED at https://x", "net::ERR_TUNNEL_CONNECTION_FAILED"]) {
    assert.equal(classifyError(new Error(m), { stage: "navigate", proxyConfigured: true }).code, "proxy_error");
  }
});

test("page fetch failure is proxy_error with proxy, network_error without (CORS never browser_unavailable)", () => {
  const e = new Error("page_fetch_failed");
  assert.equal(classifyError(e, { stage: "fetch", proxyConfigured: true }).code, "proxy_error");
  assert.equal(classifyError(e, { stage: "fetch", proxyConfigured: false }).code, "network_error");
});

test("only connect-stage refusals are browser_unavailable", () => {
  assert.equal(classifyError(new Error("connect ECONNREFUSED 10.0.0.5:9050"), { stage: "connect" }).code, "browser_unavailable");
  assert.equal(classifyError(new Error("connect ECONNREFUSED 1.2.3.4:443"), { stage: "fetch" }).code, "network_error");
  assert.equal(classifyError(new Error("CDP endpoint returned HTTP 502"), { stage: "connect" }).code, "browser_unavailable");
  const r401 = classifyError(new Error("CDP endpoint returned HTTP 401"), { stage: "connect" });
  assert.equal(r401.code, "browser_error");
  assert.ok(r401.detail.reason.includes("auth_token_rejected"));
  const r403 = classifyError(new Error("CDP endpoint returned HTTP 403"), { stage: "connect" });
  assert.equal(r403.code, "browser_error");
  assert.ok(r403.detail.reason.includes("auth_token_rejected"));
});

test("timeouts are network_error and reasons drop query strings", () => {
  const r = classifyError(new Error("Navigation timeout of 30000 ms exceeded https://a/b?token=SECRET"), { stage: "navigate" });
  assert.equal(r.code, "network_error");
  assert.ok(!r.detail.reason.includes("SECRET"));
  assert.ok(r.detail.reason.length <= 200);
});

test("BridgeFailure keeps its code", () => {
  assert.equal(classifyError(new BridgeFailure("parse_error", { stage: "fetch", reason: "x" }), { stage: "fetch" }).code, "parse_error");
});
