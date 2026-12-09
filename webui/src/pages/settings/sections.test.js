import { it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";

vi.mock("../../api/auth.js", () => ({
  changePassword: vi.fn().mockResolvedValue({ ok: true }),
  listTokens: vi.fn().mockResolvedValue({ items: [] }),
  listPermissions: vi.fn().mockResolvedValue({
    items: [
      { key: "archive_write", label: "提交归档任务" },
      { key: "mobile_import", label: "移动端/本地导入" },
      { key: "models_read", label: "查看模型库" },
    ],
  }),
  createToken: vi.fn().mockResolvedValue({
    token: "mht_secretvalue123456",
    item: {
      id: 1,
      name: "ios",
      token_prefix: "mht_secr",
      permissions: ["mobile_import"],
      status: "active",
      created_at: "2026-12-09T16:00:00+00:00",
      expires_at: null,
      last_used_at: null,
    },
  }),
  revokeToken: vi.fn().mockResolvedValue({ ok: true }),
}));
vi.mock("../../api/system.js", () => ({
  getUiSettings: vi.fn().mockResolvedValue({ theme: "dark" }),
  saveUiSettings: vi.fn().mockResolvedValue({ theme: "light" }),
}));
vi.mock("../../api/accounts.js", () => ({
  listAccounts: vi.fn().mockResolvedValue({ sites: [] }),
}));

import * as authApi from "../../api/auth.js";
import * as systemApi from "../../api/system.js";
import SettingsPage from "../SettingsPage.vue";
import PasswordSection from "./PasswordSection.vue";
import TokensSection from "./TokensSection.vue";
import ThemeSection from "./ThemeSection.vue";
import { SETTINGS_SECTIONS } from "./sections.js";

const router = () =>
  createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/:p(.*)*", component: { template: "<div/>" } }],
  });

beforeEach(() => vi.clearAllMocks());

it("设置页按注册表顺序渲染分段", async () => {
  const w = mount(SettingsPage, { global: { plugins: [router()] } });
  await flushPromises();
  expect(w.findAll("section h2").map((h) => h.text())).toEqual(
    SETTINGS_SECTIONS.map((s) => s.title),
  );
});

it("主题切换保存到服务端", async () => {
  const w = mount(ThemeSection);
  await flushPromises();
  await w.findAll("button")[0].trigger("click");
  expect(systemApi.saveUiSettings).toHaveBeenCalledWith({ theme: "light" });
  expect(document.documentElement.dataset.theme).toBe("light");
});

it("密码过短或不一致时不调用接口，成功后跳登录", async () => {
  const r = router();
  await r.push("/settings");
  const w = mount(PasswordSection, { global: { plugins: [r] } });
  const [cur, next, confirm] = w.findAll('input[type="password"]');
  await cur.setValue("old-password-123");
  await next.setValue("short");
  await confirm.setValue("short");
  await w.find("form").trigger("submit");
  expect(w.text()).toContain("新密码至少 12 位。");
  await next.setValue("new-password-123");
  await confirm.setValue("new-password-124");
  await w.find("form").trigger("submit");
  expect(w.text()).toContain("两次输入的新密码不一致。");
  expect(authApi.changePassword).not.toHaveBeenCalled();
  await confirm.setValue("new-password-123");
  await w.find("form").trigger("submit");
  await flushPromises();
  expect(authApi.changePassword).toHaveBeenCalledWith(
    "old-password-123",
    "new-password-123",
  );
  expect(r.currentRoute.value.path).toBe("/login");
});

it("创建 Token 后只显示一次原文，撤销需确认", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const w = mount(TokensSection);
  await flushPromises();
  await w.find("button.tokens__create").trigger("click");
  await w.find('input[name="token-name"]').setValue("ios");
  await w.find('input[value="mobile_import"]').setValue(true);
  await w.find("form.tokens__form").trigger("submit");
  await flushPromises();
  expect(authApi.createToken).toHaveBeenCalledWith({
    name: "ios",
    permissions: ["archive_write", "mobile_import"],
    expires_days: null,
  });
  expect(w.text()).toContain("mht_secretvalue123456");
  await w.find("button.tokens__dismiss").trigger("click");
  expect(w.text()).not.toContain("mht_secretvalue123456");
  await w.find("button.tokens__revoke").trigger("click");
  await flushPromises();
  expect(window.confirm).toHaveBeenCalled();
  expect(authApi.revokeToken).toHaveBeenCalledWith(1);
});
