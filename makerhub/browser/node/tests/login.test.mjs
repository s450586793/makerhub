import assert from "node:assert/strict";
import { test } from "node:test";
import { BridgeFailure } from "../errors.mjs";
import { hasSessionCookie, readAuthenticationState } from "../login.mjs";

const g = { key: "global", web_origin: "https://makerworld.com" };

test("session cookie must be on the site web host and unexpired", () => {
  const now = Date.now() / 1000;
  assert.equal(hasSessionCookie([{ name: "token", value: "x", domain: ".makerworld.com", expires: now + 60 }], g), true);
  assert.equal(hasSessionCookie([{ name: "token", value: "x", domain: ".makerworld.com", expires: now - 60 }], g), false);
  assert.equal(hasSessionCookie([{ name: "token", value: "x", domain: ".bambulab.com" }], g), false);
});

test("readAuthenticationState throws cloudflare_challenge on cloudflare html", async () => {
  const page = {
    content: async () => "<!doctype html><html><title>Just a moment...</title></html>",
    url: () => "https://makerworld.com/zh",
  };
  await assert.rejects(
    () => readAuthenticationState({ cookies: async () => [] }, page, g),
    (err) => err instanceof BridgeFailure && err.code === "cloudflare_challenge" && err.detail.stage === "action",
  );
});

test("readAuthenticationState returns ready when loaded, no login button, and session cookie present", async () => {
  const now = Date.now() / 1000;
  const page = {
    content: async () => "<html><body>ok</body></html>",
    url: () => "https://makerworld.com/zh",
    evaluate: async () => ({ loaded: true, login_visible: false }),
  };
  const context = {
    cookies: async () => [{ name: "token", value: "abc", domain: ".makerworld.com", expires: now + 60 }],
  };
  assert.deepEqual(await readAuthenticationState(context, page, g), { authenticated: true, reason: "ready" });
});

test("readAuthenticationState returns auth_required when login button visible or off-origin", async () => {
  const pageOffOrigin = {
    content: async () => "<html><body>login</body></html>",
    url: () => "https://bambulab.com/zh-cn/sign-in",
  };
  assert.deepEqual(
    await readAuthenticationState({ cookies: async () => [] }, pageOffOrigin, g),
    { authenticated: false, reason: "auth_required" },
  );

  const pageLoginBtn = {
    content: async () => "<html><body><button>Sign In</button></body></html>",
    url: () => "https://makerworld.com/zh",
    evaluate: async () => ({ loaded: true, login_visible: true }),
  };
  assert.deepEqual(
    await readAuthenticationState({ cookies: async () => [{ name: "token", value: "abc", domain: ".makerworld.com" }] }, pageLoginBtn, g),
    { authenticated: false, reason: "auth_required" },
  );
});
