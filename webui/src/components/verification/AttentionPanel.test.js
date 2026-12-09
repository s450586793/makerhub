import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { defineComponent } from "vue";
import { mount, flushPromises } from "@vue/test-utils";
import AttentionPanel from "./AttentionPanel.vue";
import { apiRequest } from "../../api/client.js";
import { subscribeEvents } from "../../stores/events.js";

vi.mock("../../api/client.js", () => ({
  apiRequest: vi.fn(),
}));

vi.mock("../../stores/events.js", () => ({
  EVENT_TOPICS: [
    "job.created",
    "job.updated",
    "job.progress",
    "gate.updated",
    "verification.updated",
  ],
  subscribeEvents: vi.fn(() => vi.fn()),
}));

const CaptchaStub = defineComponent({
  name: "VerificationCaptchaCard",
  props: { item: { type: Object, required: true } },
  emits: ["resolved"],
  template: '<div data-test="captcha-stub">{{ item.key }}</div>',
});

const ViewerStub = defineComponent({
  name: "VerificationViewerCard",
  props: { item: { type: Object, required: true } },
  emits: ["resolved"],
  template: '<div data-test="viewer-stub">{{ item.key }}</div>',
});

function mountPanel(props = {}) {
  return mount(AttentionPanel, {
    props,
    global: {
      stubs: {
        VerificationCaptchaCard: CaptchaStub,
        VerificationViewerCard: ViewerStub,
      },
    },
  });
}

describe("AttentionPanel", () => {
  const wrappers = [];

  beforeEach(() => {
    vi.clearAllMocks();
    subscribeEvents.mockReturnValue(vi.fn());
  });

  afterEach(() => {
    while (wrappers.length > 0) {
      wrappers.pop().unmount();
    }
  });

  it("renders nothing when empty", async () => {
    apiRequest.mockResolvedValue({ items: [] });
    const w = mountPanel();
    wrappers.push(w);
    await flushPromises();

    expect(w.find("section").exists()).toBe(false);
  });

  it("renders cards by type", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          key: "cn:captcha",
          site: "cn",
          site_label: "国内站",
          card: "captcha",
        },
        {
          key: "intl:viewer",
          site: "intl",
          site_label: "国际站",
          card: "viewer",
        },
        {
          key: "cn:recheck",
          site: "cn",
          site_label: "国内站",
          card: "info",
          state: "rechecking",
        },
      ],
    });
    const w = mountPanel();
    wrappers.push(w);
    await flushPromises();

    expect(w.find("section").exists()).toBe(true);
    expect(w.text()).toContain("需要你处理");
    const captcha = w.findComponent(CaptchaStub);
    const viewer = w.findComponent(ViewerStub);
    expect(captcha.exists()).toBe(true);
    expect(captcha.props("item").key).toBe("cn:captcha");
    expect(viewer.exists()).toBe(true);
    expect(viewer.props("item").key).toBe("intl:viewer");
    expect(w.text()).toContain("国内站 正在复测…");
  });

  it("formats rate limited retry in Asia/Shanghai", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          key: "intl:rate_limited",
          site: "intl",
          site_label: "国际站",
          card: "info",
          state: "rate_limited",
          retry_at: "2026-12-10T00:30:00+00:00",
        },
      ],
    });
    const w = mountPanel();
    wrappers.push(w);
    await flushPromises();

    expect(w.text()).toContain("国际站 被限流，将于 08:30 自动复测");
  });

  it("shows typed load error", async () => {
    apiRequest.mockRejectedValue(new Error("代理连接被重置"));
    const w = mountPanel();
    wrappers.push(w);
    await flushPromises();

    expect(w.find("section").exists()).toBe(true);
    expect(w.text()).toContain("无法获取待处理事项：代理连接被重置");
  });

  it("refreshes when a card resolves", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          key: "cn:captcha",
          site: "cn",
          site_label: "国内站",
          card: "captcha",
        },
      ],
    });
    const w = mountPanel();
    wrappers.push(w);
    await flushPromises();
    expect(apiRequest).toHaveBeenCalledTimes(1);

    w.findComponent(CaptchaStub).vm.$emit("resolved");
    await flushPromises();

    expect(apiRequest).toHaveBeenCalledTimes(2);
  });

  it("compact adds modifier class", async () => {
    apiRequest.mockResolvedValue({
      items: [
        {
          key: "cn:recheck",
          site: "cn",
          site_label: "国内站",
          card: "info",
          state: "rechecking",
        },
      ],
    });
    const w = mountPanel({ compact: true });
    wrappers.push(w);
    await flushPromises();

    expect(w.find("section").classes()).toContain("attention-panel--compact");
  });
});
