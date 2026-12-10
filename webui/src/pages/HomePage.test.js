import { describe, it, expect, vi, beforeEach } from "vitest";
import { ref } from "vue";
import { mount } from "@vue/test-utils";
import HomePage from "./HomePage.vue";

const mockItems = ref([]);
const mockError = ref("");

vi.mock("../stores/attention.js", () => ({
  useAttention: () => ({
    items: mockItems,
    error: mockError,
    refresh: vi.fn(),
  }),
}));

describe("HomePage", () => {
  beforeEach(() => {
    mockItems.value = [];
    mockError.value = "";
  });

  it("home page shows attention panel first", () => {
    const w = mount(HomePage, {
      global: {
        stubs: {
          AttentionPanel: {
            name: "AttentionPanel",
            props: ["compact"],
            template: "<section data-test='attention'/>",
          },
        },
      },
    });
    const panel = w.findComponent({ name: "AttentionPanel" });
    expect(panel.exists()).toBe(true);
    expect(panel.props("compact")).toBeFalsy();

    const children = Array.from(w.find(".home-page").element.children);
    const toolbarIdx = children.findIndex((el) =>
      el.classList.contains("app-page-toolbar"),
    );
    const attentionIdx = children.findIndex(
      (el) => el.getAttribute("data-test") === "attention",
    );
    const emptyIdx = children.findIndex((el) =>
      el.classList.contains("empty-state"),
    );
    expect(toolbarIdx).toBeGreaterThanOrEqual(0);
    expect(attentionIdx).toBeGreaterThan(toolbarIdx);
    expect(emptyIdx).toBeGreaterThan(attentionIdx);
  });

  it("hides empty state when attention items or error exist", async () => {
    const w = mount(HomePage, {
      global: {
        stubs: {
          AttentionPanel: {
            name: "AttentionPanel",
            template: "<section data-test='attention'/>",
          },
        },
      },
    });
    expect(w.find(".empty-state").exists()).toBe(true);

    mockItems.value = [{ key: "k1", card: "info", site_label: "CN", state: "rechecking" }];
    await w.vm.$nextTick();
    expect(w.find(".empty-state").exists()).toBe(false);

    mockItems.value = [];
    mockError.value = "请求失败";
    await w.vm.$nextTick();
    expect(w.find(".empty-state").exists()).toBe(false);
  });
});
