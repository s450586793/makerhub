import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import VerificationViewerCard from "./VerificationViewerCard.vue";
import { apiRequest } from "../../api/client.js";

vi.mock("../../api/client.js", () => ({ apiRequest: vi.fn() }));

const item = {
  key: "cn:viewer",
  site: "cn",
  site_label: "国内站",
  card: "viewer",
  kinds: ["browse"],
  state: "cloudflare_challenge",
  viewer_path: "/api/verification/cn/viewer",
  embeddable: true,
};

function setVisibilityState(value) {
  Object.defineProperty(document, "visibilityState", {
    value,
    configurable: true,
  });
}

describe("VerificationViewerCard", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    apiRequest.mockResolvedValue({ ok: true });
    setVisibilityState("visible");
  });

  afterEach(() => {
    setVisibilityState("visible");
    vi.useRealTimers();
  });

  it("embeds viewer iframe with link and no buttons", () => {
    const w = mount(VerificationViewerCard, { props: { item } });
    const iframe = w.find("iframe");
    expect(iframe.exists()).toBe(true);
    expect(iframe.attributes("src")).toBe("/api/verification/cn/viewer");
    expect(iframe.attributes("title")).toBe("CloakBrowser");
    expect(iframe.attributes("referrerpolicy")).toBe("no-referrer");
    expect(iframe.attributes("allow")).toContain("clipboard-read");
    expect(iframe.attributes("allow")).toContain("clipboard-write");

    const a = w.find('a[href="/api/verification/cn/viewer"]');
    expect(a.exists()).toBe(true);
    expect(a.attributes("target")).toBe("_blank");
    expect(a.attributes("rel")).toContain("noopener");

    expect(w.text()).toContain("请在下方窗口完成 Cloudflare 验证");
    expect(w.findAll("button")).toHaveLength(0);
    w.unmount();
  });

  it("falls back to link when not embeddable", () => {
    const w = mount(VerificationViewerCard, {
      props: { item: { ...item, embeddable: false } },
    });
    expect(w.find("iframe").exists()).toBe(false);
    expect(w.text()).toContain("无法嵌入 CloakBrowser 窗口");
    const a = w.find('a[href="/api/verification/cn/viewer"]');
    expect(a.exists()).toBe(true);
    expect(a.attributes("target")).toBe("_blank");
    expect(a.attributes("rel")).toContain("noopener");
    expect(w.findAll("button")).toHaveLength(0);
    w.unmount();
  });

  it("falls back after load timeout", async () => {
    const w = mount(VerificationViewerCard, { props: { item } });
    expect(w.find("iframe").exists()).toBe(true);

    await vi.advanceTimersByTimeAsync(8000);
    await flushPromises();

    expect(w.find("iframe").exists()).toBe(false);
    expect(w.text()).toContain("无法嵌入 CloakBrowser 窗口");
    const a = w.find('a[href="/api/verification/cn/viewer"]');
    expect(a.exists()).toBe(true);
    w.unmount();
  });

  it("keeps iframe once loaded", async () => {
    const w = mount(VerificationViewerCard, { props: { item } });
    await w.find("iframe").trigger("load");

    await vi.advanceTimersByTimeAsync(8000);
    await flushPromises();

    expect(w.find("iframe").exists()).toBe(true);
    expect(w.text()).not.toContain("无法嵌入 CloakBrowser 窗口");
    w.unmount();
  });

  it("falls back on iframe error", async () => {
    const w = mount(VerificationViewerCard, { props: { item } });
    await w.find("iframe").trigger("error");
    await flushPromises();

    expect(w.find("iframe").exists()).toBe(false);
    expect(w.text()).toContain("无法嵌入 CloakBrowser 窗口");
    expect(w.find('a[href="/api/verification/cn/viewer"]').exists()).toBe(true);
    w.unmount();
  });

  it("shows config hint when viewer not configured", () => {
    const w = mount(VerificationViewerCard, {
      props: { item: { ...item, viewer_path: null } },
    });
    expect(w.text()).toContain("MAKERHUB_CLOAKBROWSER_PUBLIC_URL");
    expect(w.find("iframe").exists()).toBe(false);
    expect(w.find("a").exists()).toBe(false);
    w.unmount();
  });

  it("shows auth_expired and verification_required copy", () => {
    const wAuth = mount(VerificationViewerCard, {
      props: { item: { ...item, state: "auth_expired" } },
    });
    expect(wAuth.text()).toContain("登录已过期");
    wAuth.unmount();

    const wReq = mount(VerificationViewerCard, {
      props: { item: { ...item, state: "verification_required" } },
    });
    expect(wReq.text()).toContain("请在下方窗口打开任一模型完成 MW 验证");
    wReq.unmount();
  });

  it("rechecks every 20s only when visible and cleans up on unmount", async () => {
    const w = mount(VerificationViewerCard, { props: { item } });
    expect(apiRequest).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(20000);
    await flushPromises();
    expect(apiRequest).toHaveBeenCalledTimes(1);
    expect(apiRequest).toHaveBeenCalledWith(
      "/api/verification/cn/recheck",
      expect.objectContaining({ method: "POST" }),
    );

    setVisibilityState("hidden");
    await vi.advanceTimersByTimeAsync(60000);
    await flushPromises();
    expect(apiRequest).toHaveBeenCalledTimes(1);

    setVisibilityState("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    await flushPromises();
    expect(apiRequest).toHaveBeenCalledTimes(2);

    w.unmount();
    await vi.advanceTimersByTimeAsync(40000);
    document.dispatchEvent(new Event("visibilitychange"));
    await flushPromises();
    expect(apiRequest).toHaveBeenCalledTimes(2);
  });

  it("ignores recheck errors silently", async () => {
    apiRequest.mockRejectedValue(new Error("network down"));
    const w = mount(VerificationViewerCard, { props: { item } });
    await w.find("iframe").trigger("load");

    await vi.advanceTimersByTimeAsync(20000);
    await flushPromises();

    expect(apiRequest).toHaveBeenCalledTimes(1);
    expect(w.find("iframe").exists()).toBe(true);

    await vi.advanceTimersByTimeAsync(20000);
    await flushPromises();
    expect(apiRequest).toHaveBeenCalledTimes(2);
    w.unmount();
  });
});
