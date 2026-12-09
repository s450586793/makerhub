import { mount } from "@vue/test-utils";
import { it, expect } from "vitest";
import GateBadge from "./GateBadge.vue";

it("renders kind prefix, state label and class", () => {
  const w = mount(GateBadge, {
    props: { kind: "three_mf", gate: { state: "verification_required" } },
  });
  expect(w.text()).toContain("3MF");
  expect(w.text()).toContain("需验证");
  expect(w.classes()).toContain("is-verification_required");
});

it("renders rate_limited with Asia/Shanghai HH:mm retry_at", () => {
  const w = mount(GateBadge, {
    props: {
      kind: "browse",
      gate: {
        state: "rate_limited",
        retry_at: "2026-12-10T01:30:00Z",
      },
    },
  });
  expect(w.text()).toContain("浏览");
  expect(w.text()).toContain("限流中");
  expect(w.text()).toContain("09:30");
  expect(w.classes()).toContain("is-rate_limited");
});
