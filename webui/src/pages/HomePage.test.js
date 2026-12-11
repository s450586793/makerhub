import { describe, it, expect, vi, beforeEach } from "vitest";
import { ref } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import HomePage from "./HomePage.vue";
import { apiRequest } from "../api/client.js";

const mockItems = ref([]);
const mockError = ref("");
const mockRefresh = vi.fn();

vi.mock("../stores/attention.js", () => ({
  useAttention: () => ({
    items: mockItems,
    error: mockError,
    refresh: mockRefresh,
  }),
}));

vi.mock("../api/client.js", () => ({
  apiRequest: vi.fn(),
}));

const stubs = {
  RouterLink: {
    props: ["to"],
    template: '<a :href="to"><slot /></a>',
  },
  VerificationViewerCard: {
    props: ["item"],
    emits: ["resolved"],
    template: '<div data-test="viewer-modal-card">{{ item.site }}</div>',
  },
  VerificationCaptchaCard: {
    props: ["item"],
    emits: ["resolved"],
    template: '<div data-test="captcha-modal-card">{{ item.site }}</div>',
  },
};

function setupDefaultApiMocks() {
  apiRequest.mockImplementation((path) => {
    if (path === "/api/accounts") {
      return Promise.resolve({
        sites: [
          {
            key: "cn",
            label: "国内站",
            account: { user_id: "1", display_name: "艾斯" },
            gates: {
              browse: { state: "ok" },
              three_mf: { state: "ok" },
            },
            viewer_url: "http://llq.ace-station.top:1111",
          },
          {
            key: "global",
            label: "国际站",
            account: { user_id: "2", display_name: "demo" },
            gates: {
              browse: { state: "blocked", reason_code: "cloudflare_challenge" },
              three_mf: { state: "unknown" },
            },
            viewer_url: "http://llq.ace-station.top:1111",
          },
        ],
      });
    }
    if (path.startsWith("/api/models")) {
      return Promise.resolve({ total: 7209, items: [] });
    }
    if (path.startsWith("/api/archive/missing-3mf")) {
      return Promise.resolve({ total: 12, items: [] });
    }
    if (path === "/api/subscriptions") {
      return Promise.resolve({
        items: [
          { id: 1, enabled: true, last_error: null },
          { id: 2, enabled: false, last_error: { code: "err" } },
        ],
      });
    }
    if (path === "/api/jobs/counts") {
      return Promise.resolve({
        counts: { running: 2, queued: 5, blocked: 1, failed: 0 },
      });
    }
    return Promise.resolve({ ok: true });
  });
}

describe("HomePage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockItems.value = [];
    mockError.value = "";
    setupDefaultApiMocks();
  });

  it("renders dashboard status cards and empty attention state", async () => {
    const w = mount(HomePage, { global: { stubs } });
    await flushPromises();

    expect(w.find('[data-test="card-models"]').text()).toContain("7,209");
    expect(w.find('[data-test="card-models"]').text()).toContain("缺失 3MF 12");
    expect(w.find('[data-test="card-subscriptions"]').text()).toContain("1");
    expect(w.find('[data-test="card-subscriptions"]').text()).toContain("/ 2");
    expect(w.find('[data-test="card-jobs"]').text()).toContain("7");
    expect(w.find('[data-test="site-row-cn"]').text()).toContain("艾斯");
    expect(w.find('[data-test="site-row-global"]').text()).toContain("弹窗处理");
    expect(w.find('[data-test="attention-empty"]').exists()).toBe(true);
  });

  it("renders manual action entries and opens modal on click", async () => {
    mockItems.value = [
      {
        key: "cn:viewer",
        site: "cn",
        site_label: "国内站",
        card: "viewer",
        state: "cloudflare_challenge",
        viewer_path: "/api/verification/cn/viewer",
        embeddable: true,
      },
    ];

    const w = mount(HomePage, { global: { stubs } });
    await flushPromises();

    expect(w.find('[data-test="attention-empty"]').exists()).toBe(false);
    const jump = w.find('[data-test="attention-jump-cn:viewer"]');
    expect(jump.attributes("href")).toBe("/api/verification/cn/viewer");
    expect(jump.attributes("target")).toBe("_blank");

    await w.find('[data-test="attention-modal-cn:viewer"]').trigger("click");
    expect(w.find('[data-test="action-modal"]').exists()).toBe(true);
    expect(w.find('[data-test="viewer-modal-card"]').text()).toBe("cn");

    await w.find('[data-test="modal-close"]').trigger("click");
    expect(w.find('[data-test="action-modal"]').exists()).toBe(false);
  });
});
