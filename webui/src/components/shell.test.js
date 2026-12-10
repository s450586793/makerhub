import { it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";

vi.mock("../api/auth.js", () => ({
  logout: vi.fn().mockResolvedValue({ ok: true }),
  fetchMe: vi.fn(),
}));
vi.mock("../api/system.js", () => ({
  getUiSettings: vi.fn().mockResolvedValue({ theme: "auto" }),
  saveUiSettings: vi.fn(),
}));

import ThemeSegment from "./ThemeSegment.vue";
import UserMenu from "./UserMenu.vue";
import AppShell from "./AppShell.vue";
import { NAV_ITEMS } from "../navigation.js";

it("ThemeSegment 发出 update:modelValue 且 aria-pressed 正确", async () => {
  const w = mount(ThemeSegment, { props: { modelValue: "auto" } });
  expect(w.findAll("button").map((b) => b.attributes("aria-pressed"))).toEqual([
    "false",
    "false",
    "true",
  ]);
  await w.findAll("button")[1].trigger("click");
  expect(w.emitted("update:modelValue")[0]).toEqual(["dark"]);
});

it("UserMenu 点击退出发出 logout", async () => {
  const w = mount(UserMenu, {
    props: { username: "admin", displayName: "", version: "v1-beta" },
  });
  await w.find("button.user-menu__avatar").trigger("click");
  expect(w.text()).toContain("v1-beta");
  await w.find("button.user-menu__logout").trigger("click");
  expect(w.emitted("logout")).toHaveLength(1);
});

it("AppShell 渲染全部导航项", async () => {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/:p(.*)*", component: { template: "<div/>" } }],
  });
  await router.push("/");
  const w = mount(AppShell, { global: { plugins: [router] } });
  for (const item of NAV_ITEMS) expect(w.text()).toContain(item.label);
});
