import { mount, flushPromises } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";
import { vi, expect, test, beforeEach } from "vitest";

vi.mock("../api/auth.js", () => ({
  changePassword: vi.fn().mockResolvedValue({ ok: true }),
  listTokens: vi.fn().mockResolvedValue({ items: [] }),
  listPermissions: vi.fn().mockResolvedValue({ items: [] }),
  createToken: vi.fn(),
  revokeToken: vi.fn(),
}));
vi.mock("../api/system.js", () => ({
  getUiSettings: vi.fn().mockResolvedValue({ theme: "dark" }),
  saveUiSettings: vi.fn().mockResolvedValue({ theme: "dark" }),
}));
vi.mock("../api/accounts.js", () => ({
  listAccounts: vi.fn().mockResolvedValue({ sites: [] }),
}));
vi.mock("../api/sharing.js", () => ({
  getSharingConfig: vi.fn().mockResolvedValue({
    public_base_url: "https://share.example.com",
    default_expires_days: 7,
    include_images: true,
    include_model_files: true,
    model_file_types: ["3mf", "stl"],
    include_attachments: true,
    attachment_file_types: ["pdf"],
    include_comments: false,
  }),
  saveSharingConfig: vi.fn().mockResolvedValue({
    public_base_url: "https://new.example.com",
    default_expires_days: 14,
  }),
  testSharingConfig: vi.fn().mockResolvedValue({
    ok: true,
    message: "公开访问地址可用，检测到 MakerHub v1.0.0。",
  }),
  listShares: vi.fn().mockResolvedValue({
    success: true,
    items: [
      {
        id: "share_abc",
        created_at: "2026-12-10T01:00:00",
        expires_at: "2026-12-17T01:00:00",
        expired: false,
        model_count: 1,
        file_count: 2,
        share_code: "MH3.abc",
        models: [{ title: "测试模型", file_count: 2 }],
      },
    ],
  }),
  revokeShare: vi.fn().mockResolvedValue({
    success: true,
    items: [],
  }),
  cleanupExpiredShares: vi.fn().mockResolvedValue({
    success: true,
    removed_count: 1,
    items: [],
  }),
  generateMobileToken: vi.fn().mockResolvedValue({
    success: true,
    enabled: true,
    token: "mhi_secret_token_12345",
    token_prefix: "mhi_secr",
    message: "移动端导入 Token 已生成。",
  }),
  disableMobileToken: vi.fn().mockResolvedValue({
    success: true,
    enabled: false,
    message: "移动端导入 Token 已停用。",
  }),
}));

import * as sharingApi from "../api/sharing.js";
import SettingsPage from "./SettingsPage.vue";

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/:p(.*)*", component: { template: "<div />" } }],
  });
}

beforeEach(() => {
  vi.clearAllMocks();
});

test("SettingsPage renders mobile token one-time secret and supports disable", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText },
    configurable: true,
  });

  const w = mount(SettingsPage, { global: { plugins: [makeRouter()] } });
  await flushPromises();

  await w.find('[data-test="generate-mobile-token-btn"]').trigger("click");
  await flushPromises();
  expect(sharingApi.generateMobileToken).toHaveBeenCalledTimes(1);
  expect(w.text()).toContain("mhi_secret_token_12345");

  await w.find('[data-test="copy-mobile-token-btn"]').trigger("click");
  expect(writeText).toHaveBeenCalledWith("mhi_secret_token_12345");

  await w.find('[data-test="dismiss-mobile-token-btn"]').trigger("click");
  expect(w.text()).not.toContain("mhi_secret_token_12345");

  await w.find('[data-test="disable-mobile-token-btn"]').trigger("click");
  await flushPromises();
  expect(sharingApi.disableMobileToken).toHaveBeenCalledTimes(1);
});

test("SettingsPage manages sharing config, connectivity test, and shares list", async () => {
  const w = mount(SettingsPage, { global: { plugins: [makeRouter()] } });
  await flushPromises();

  const urlInput = w.find('[data-test="sharing-public-url-input"]');
  expect(urlInput.element.value).toBe("https://share.example.com");

  await urlInput.setValue("https://new.example.com");
  await w.find('[data-test="save-sharing-config-btn"]').trigger("click");
  await flushPromises();
  expect(sharingApi.saveSharingConfig).toHaveBeenCalledWith(
    expect.objectContaining({ public_base_url: "https://new.example.com" }),
  );

  await w.find('[data-test="test-sharing-config-btn"]').trigger("click");
  await flushPromises();
  expect(sharingApi.testSharingConfig).toHaveBeenCalledWith(
    expect.objectContaining({ public_base_url: "https://new.example.com" }),
  );
  expect(w.text()).toContain("公开访问地址可用");

  expect(w.text()).toContain("测试模型");
  await w.find('[data-test="revoke-share-btn"]').trigger("click");
  await flushPromises();
  expect(sharingApi.revokeShare).toHaveBeenCalledWith("share_abc");

  await w.find('[data-test="cleanup-shares-btn"]').trigger("click");
  await flushPromises();
  expect(sharingApi.cleanupExpiredShares).toHaveBeenCalledTimes(1);
});
