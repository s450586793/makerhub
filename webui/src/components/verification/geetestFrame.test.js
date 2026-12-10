import { describe, it, expect } from "vitest";
import { createGeetestFrame } from "./geetestFrame.js";

const challenge = { challenge_id: "challenge-1", captcha_id: "11111111111111111111111111111111" };
const proof = { captcha_id: challenge.captcha_id, lot_number: "lot", pass_token: "pass", gen_time: "123", captcha_output: "output" };

function harness(patch = {}) {
  const handlers = new Map();
  const timers = new Map();
  const callbacks = [];
  const attributes = {};
  const frame = { contentWindow: {}, setAttribute: (key, value) => { attributes[key] = value; }, remove() { this.removed = true; } };
  const container = { appendChild: (value) => expect(value).toBe(frame) };
  const windowObject = { addEventListener: (name, fn) => handlers.set(name, fn), removeEventListener: (name, fn) => { if (handlers.get(name) === fn) handlers.delete(name); } };
  let timerId = 0;
  const host = createGeetestFrame({
    container,
    challenge,
    windowObject,
    documentObject: { createElement: () => frame },
    onReady: () => callbacks.push(["ready"]),
    onSuccess: (value) => callbacks.push(["success", value]),
    onError: (value) => callbacks.push(["error", value]),
    onClose: () => callbacks.push(["close"]),
    schedule: (callback) => { timers.set(++timerId, callback); return timerId; },
    unschedule: (id) => timers.delete(id),
    ...patch,
  });
  const nonce = frame.srcdoc.match(/"nonce":"([a-f0-9]+)"/)[1];
  const send = (type, payload = {}, event = {}) => handlers.get("message")?.({
    origin: "null",
    source: frame.contentWindow,
    data: { channel: "makerhub-geetest", nonce, type, ...payload },
    ...event,
  });
  return { host, frame, attributes, handlers, callbacks, timers, nonce, send };
}

describe("geetestFrame", () => {
  it("SDK lives in an opaque sandbox with a fixed official script and a unique nonce", () => {
    const first = harness();
    const second = harness();
    expect(first.attributes.sandbox).toBe("allow-scripts");
    expect(first.attributes.referrerpolicy).toBe("no-referrer");
    expect(first.attributes.class).toBe("verification-captcha__frame");
    expect(first.frame.srcdoc).toMatch(/https:\/\/static\.geetest\.com\/v4\/gt4\.js/);
    expect(first.frame.srcdoc).toMatch(/initGeetest4/);
    expect(first.frame.srcdoc).toMatch(/getValidate/);
    expect(first.frame.srcdoc).toMatch(/showCaptcha/);
    expect(first.nonce).not.toBe(second.nonce);
    first.host.destroy();
    second.host.destroy();
  });

  it("messages require the exact source, opaque origin, channel and nonce", () => {
    const page = harness();
    page.send("ready", {}, { source: {} });
    page.send("ready", {}, { origin: "https://evil.test" });
    page.send("ready", { nonce: "stale" });
    page.send("ready", { channel: "other" });
    expect(page.callbacks).toEqual([]);
    page.send("ready");
    expect(page.callbacks).toEqual([["ready"]]);
    expect(page.timers.size).toBe(0);
    page.host.destroy();
  });

  it("only the current captcha proof succeeds once and private or extra SDK fields are discarded", () => {
    const page = harness();
    page.send("success", { proof: { ...proof, captcha_id: "other" } });
    expect(page.callbacks[0][0]).toBe("error");
    const valid = harness();
    valid.send("success", { proof: { ...proof, private: "discard" } });
    valid.send("success", { proof });
    expect(valid.callbacks).toEqual([["success", proof]]);
    expect(valid.timers.size).toBe(0);
    valid.host.destroy();
  });

  it("destroy and timeout detach the frame and invalidate late callbacks", () => {
    const page = harness();
    const listener = page.handlers.get("message");
    page.host.destroy();
    listener({ origin: "null", source: page.frame.contentWindow, data: { channel: "makerhub-geetest", nonce: page.nonce, type: "success", proof } });
    expect(page.frame.removed).toBe(true);
    expect(page.handlers.size).toBe(0);
    expect(page.timers.size).toBe(0);
    expect(page.callbacks).toEqual([]);
    const timeout = harness();
    [...timeout.timers.values()][0]();
    expect(timeout.callbacks[0][1]).toMatch(/超时/);
    expect(timeout.frame.removed).toBe(true);
  });

  it("SDK failures and close are terminal and do not expose upstream errors", () => {
    const failed = harness();
    failed.send("error", { error: "sensitive upstream detail" });
    expect(failed.callbacks).toEqual([["error", "验证码加载失败，请重试。"]]);
    failed.send("success", { proof });
    expect(failed.callbacks.length).toBe(1);
    const closed = harness();
    closed.send("close");
    expect(closed.callbacks).toEqual([["close"]]);
    expect(closed.frame.removed).toBe(true);
  });

  it("untrusted SDK servers and malformed challenge configuration are rejected", () => {
    for (const config of [
      { ...challenge, api_servers: ["evil.test"] },
      { ...challenge, static_servers: ["static.geetest.com@evil.test"] },
      { ...challenge, captcha_id: "</script>" },
      { captcha_id: "captcha-1" },
    ]) {
      expect(() => harness({ challenge: config })).toThrow(/验证配置/);
    }
    const page = harness({ challenge: { ...challenge, api_servers: ["gcaptcha4.geetest.com"], static_servers: ["static.geetest.com"] } });
    expect(page.frame.srcdoc).toMatch(/apiServers/);
    expect(page.frame.srcdoc).toMatch(/staticServers/);
    page.host.destroy();
  });
});
