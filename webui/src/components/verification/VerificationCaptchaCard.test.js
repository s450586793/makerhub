import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import VerificationCaptchaCard from "./VerificationCaptchaCard.vue";
import { apiRequest } from "../../api/client.js";
import { subscribeEvents } from "../../stores/events.js";
import { createGeetestFrame } from "./geetestFrame.js";

vi.mock("../../api/client.js", () => ({ apiRequest: vi.fn() }));
vi.mock("../../stores/events.js", () => ({
  subscribeEvents: vi.fn(() => vi.fn()),
}));
vi.mock("./geetestFrame.js", () => ({
  createGeetestFrame: vi.fn(() => ({ destroy: vi.fn() })),
}));

const item = {
  key: "cn:captcha",
  site: "cn",
  site_label: "国内站",
  card: "captcha",
  kinds: ["three_mf"],
  state: "verification_required",
};

const challengeState = (id = "c1", expiresInMs = 600000) => ({
  site: "cn",
  status: "challenge",
  challenge: { challenge_id: id, captcha_id: "a".repeat(32) },
  expires_at: new Date(Date.now() + expiresInMs).toISOString(),
  kinds: ["three_mf"],
  error_code: null,
  retry_after: null,
});

const proof = {
  captcha_id: "a".repeat(32),
  lot_number: "lot",
  pass_token: "pass",
  gen_time: "123",
  captcha_output: "out",
};

describe("VerificationCaptchaCard", () => {
  let unsubscribeMock;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-10T00:00:00Z"));
    vi.clearAllMocks();
    unsubscribeMock = vi.fn();
    subscribeEvents.mockReturnValue(unsubscribeMock);
    createGeetestFrame.mockImplementation(() => ({ destroy: vi.fn() }));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders inline captcha without buttons", async () => {
    apiRequest.mockResolvedValue(challengeState());
    const w = mount(VerificationCaptchaCard, { props: { item } });
    await flushPromises();

    expect(w.text()).toContain("国内站 · MW 验证");
    expect(apiRequest).toHaveBeenCalledWith("/api/verification/cn/session", {
      method: "POST",
    });
    expect(createGeetestFrame).toHaveBeenCalledWith(
      expect.objectContaining({
        container: w.find(".verification-captcha").element,
        challenge: expect.objectContaining({ challenge_id: "c1" }),
      }),
    );
    expect(w.findAll("button")).toHaveLength(0);
    w.unmount();
  });

  it("submits proof from the official widget", async () => {
    apiRequest
      .mockResolvedValueOnce(challengeState("c1"))
      .mockResolvedValueOnce({
        site: "cn",
        status: "completed",
        challenge: null,
        error_code: null,
        retry_after: null,
      });

    const w = mount(VerificationCaptchaCard, { props: { item } });
    await flushPromises();

    await createGeetestFrame.mock.calls[0][0].onSuccess(proof);
    await flushPromises();

    expect(apiRequest).toHaveBeenCalledWith(
      "/api/verification/cn/session/complete",
      { method: "POST", body: { challenge_id: "c1", proof } },
    );
    w.unmount();
  });

  it("emits resolved on completed", async () => {
    const completedState = {
      site: "cn",
      status: "completed",
      challenge: null,
      error_code: null,
      retry_after: null,
    };
    apiRequest
      .mockResolvedValueOnce(challengeState("c1"))
      .mockResolvedValueOnce(completedState);

    const w = mount(VerificationCaptchaCard, { props: { item } });
    await flushPromises();

    await createGeetestFrame.mock.calls[0][0].onSuccess(proof);
    await flushPromises();

    expect(w.emitted("resolved")).toHaveLength(1);
    expect(w.emitted("resolved")[0][0]).toEqual(completedState);
    expect(w.text()).toContain("验证已通过");
    w.unmount();
  });

  it("remounts widget after close", async () => {
    const firstFrame = { destroy: vi.fn() };
    const secondFrame = { destroy: vi.fn() };
    createGeetestFrame
      .mockReturnValueOnce(firstFrame)
      .mockReturnValueOnce(secondFrame);
    apiRequest.mockResolvedValue(challengeState("c1"));

    const w = mount(VerificationCaptchaCard, { props: { item } });
    await flushPromises();

    createGeetestFrame.mock.calls[0][0].onClose();
    await vi.advanceTimersByTimeAsync(3000);

    expect(createGeetestFrame).toHaveBeenCalledTimes(2);
    expect(firstFrame.destroy).toHaveBeenCalled();
    w.unmount();
  });

  it("applies SSE session updates for its site", async () => {
    apiRequest.mockResolvedValue(challengeState("c1"));
    const w = mount(VerificationCaptchaCard, { props: { item } });
    await flushPromises();

    const [prefixes, onEvent] = subscribeEvents.mock.calls[0];
    expect(prefixes).toEqual(["verification."]);

    onEvent("verification.updated", {
      site: "cn",
      status: "completed",
      challenge: null,
      error_code: null,
      retry_after: null,
    });
    await flushPromises();

    expect(w.emitted("resolved")).toHaveLength(1);
    w.unmount();
  });

  it("shows error status with typed reason and code on failure", async () => {
    apiRequest.mockResolvedValue({
      site: "cn",
      status: "failed",
      challenge: null,
      error_code: "network_error",
      retry_after: null,
    });

    const w = mount(VerificationCaptchaCard, { props: { item } });
    await flushPromises();

    const errEl = w.find(".form-status.is-error");
    expect(errEl.exists()).toBe(true);
    expect(errEl.text()).toContain("network_error");
    expect(errEl.text()).toContain("网络请求失败或超时");
    w.unmount();
  });

  it("cleans up on unmount", async () => {
    const frame = { destroy: vi.fn() };
    createGeetestFrame.mockReturnValue(frame);
    apiRequest.mockResolvedValue(challengeState("c1", 1000));

    const w = mount(VerificationCaptchaCard, { props: { item } });
    await flushPromises();

    expect(apiRequest).toHaveBeenCalledTimes(1);
    w.unmount();

    expect(frame.destroy).toHaveBeenCalled();
    expect(unsubscribeMock).toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(3600000);
    expect(apiRequest).toHaveBeenCalledTimes(1);
  });
});
