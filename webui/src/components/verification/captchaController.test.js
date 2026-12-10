import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { createCaptchaController, RETRY_DELAYS_MS } from "./captchaController.js";

const challengeState = (id = "c1", expiresInMs = 600000) => ({
  site: "cn",
  status: "challenge",
  challenge: { challenge_id: id, captcha_id: "a".repeat(32) },
  expires_at: new Date(Date.now() + expiresInMs).toISOString(),
  kinds: ["three_mf"],
  error_code: null,
  retry_after: null,
});

describe("captchaController", () => {
  let request, states, visible, visibleCb;
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-10T00:00:00Z"));
    states = [];
    visible = true;
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  const make = () => createCaptchaController({
    site: "cn",
    request,
    onChange: (s) => states.push(s),
    isVisible: () => visible,
    onVisible: (cb) => { visibleCb = cb; return () => {}; },
  });

  it("ensures a session on start", async () => {
    request = vi.fn().mockResolvedValue(challengeState());
    await make().start();
    expect(request).toHaveBeenCalledWith("POST", "/api/verification/cn/session");
    expect(states.at(-1).status).toBe("challenge");
  });

  it("refetches when the challenge expires", async () => {
    request = vi.fn().mockResolvedValueOnce(challengeState("c1", 1000)).mockResolvedValue(challengeState("c2"));
    await make().start();
    await vi.advanceTimersByTimeAsync(1000);
    expect(request).toHaveBeenCalledTimes(2);
    expect(states.at(-1).challenge.challenge_id).toBe("c2");
  });

  it("does not refetch while hidden", async () => {
    request = vi.fn().mockResolvedValueOnce(challengeState("c1", 1000)).mockResolvedValue(challengeState("c2"));
    await make().start();
    visible = false;
    await vi.advanceTimersByTimeAsync(3600000);
    expect(request).toHaveBeenCalledTimes(1);
    visible = true;
    visibleCb();
    await vi.runOnlyPendingTimersAsync();
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("backs off after failures", async () => {
    request = vi.fn().mockResolvedValue({ site: "cn", status: "failed", error_code: "network_error", retry_after: null, challenge: null });
    await make().start();
    for (const [i, ms] of [...RETRY_DELAYS_MS, 60000].entries()) {
      await vi.advanceTimersByTimeAsync(ms);
      expect(request).toHaveBeenCalledTimes(i + 2);
    }
  });

  it("submits each challenge once", async () => {
    const proof = { captcha_id: "a".repeat(32), lot_number: "lot", pass_token: "pass", gen_time: "123", captcha_output: "out" };
    request = vi.fn()
      .mockResolvedValueOnce(challengeState("c1"))
      .mockResolvedValueOnce({ site: "cn", status: "completed", challenge: null, error_code: null, retry_after: null });
    const controller = make();
    await controller.start();
    await Promise.all([controller.complete("c1", proof), controller.complete("c1", proof)]);
    expect(request).toHaveBeenCalledTimes(2);
    expect(request).toHaveBeenNthCalledWith(2, "POST", "/api/verification/cn/session/complete", { challenge_id: "c1", proof });
  });

  it("re-ensures when session vanished", async () => {
    const proof = { captcha_id: "a".repeat(32), lot_number: "lot", pass_token: "pass", gen_time: "123", captcha_output: "out" };
    const notFound = Object.assign(new Error("not found"), { code: "verification_session_not_found", status: 404 });
    request = vi.fn()
      .mockResolvedValueOnce(challengeState("c1"))
      .mockRejectedValueOnce(notFound)
      .mockResolvedValueOnce(challengeState("c2"));
    const controller = make();
    await controller.start();
    await controller.complete("c1", proof);
    expect(request).toHaveBeenCalledTimes(3);
    expect(request).toHaveBeenNthCalledWith(3, "POST", "/api/verification/cn/session");
    expect(states.at(-1).challenge.challenge_id).toBe("c2");
  });

  it("stops on verification_not_needed", async () => {
    const notNeeded = Object.assign(new Error("not needed"), { code: "verification_not_needed", status: 409 });
    request = vi.fn().mockRejectedValue(notNeeded);
    await make().start();
    expect(states.at(-1).status).toBe("cancelled");
    await vi.advanceTimersByTimeAsync(120000);
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("ignores events of other sites and stops on completed", async () => {
    request = vi.fn().mockResolvedValue(challengeState("c1", 5000));
    const controller = make();
    await controller.start();
    const countBefore = states.length;
    controller.applyEvent({ site: "global", status: "completed" });
    expect(states.length).toBe(countBefore);
    controller.applyEvent({ site: "cn", status: "completed", challenge: null });
    expect(states.at(-1).status).toBe("completed");
    await vi.advanceTimersByTimeAsync(600000);
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("stop clears timers", async () => {
    request = vi.fn().mockResolvedValue(challengeState("c1", 1000));
    const controller = make();
    await controller.start();
    controller.stop();
    await vi.advanceTimersByTimeAsync(3600000);
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("ignores late responses after stop", async () => {
    let resolveReq;
    request = vi.fn().mockImplementation(() => new Promise((resolve) => { resolveReq = resolve; }));
    const controller = make();
    const pending = controller.start();
    controller.stop();
    resolveReq(challengeState("c1", 1000));
    await pending;
    expect(states).toEqual([]);
  });

  it("respects retry_after when greater than backoff", async () => {
    const retryAfter = new Date(Date.now() + 45000).toISOString();
    request = vi.fn().mockResolvedValue({ site: "cn", status: "failed", error_code: "rate_limited", retry_after: retryAfter, challenge: null });
    await make().start();
    await vi.advanceTimersByTimeAsync(15000);
    expect(request).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(30000);
    expect(request).toHaveBeenCalledTimes(2);
  });
});
