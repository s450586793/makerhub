import { describe, it, expect } from "vitest";
import { mount } from "@vue/test-utils";
import HomePage from "./HomePage.vue";

describe("HomePage", () => {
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
});
