import { mount, flushPromises } from "@vue/test-utils";
import { it, expect, vi, beforeEach } from "vitest";

vi.mock("../../api/accounts.js", () => ({
  openLogin: vi.fn(),
  checkAccount: vi.fn(),
  unlinkAccount: vi.fn(),
  saveProxy: vi.fn(),
  testProxy: vi.fn(),
}));

import {
  openLogin,
  checkAccount,
  unlinkAccount,
} from "../../api/accounts.js";
import SiteAccountCard from "./SiteAccountCard.vue";

const view = {
  key: "cn",
  label: "国内站",
  web_origin: "https://makerworld.com.cn",
  account: null,
  proxy: { configured: false, display: null },
  viewer_url: null,
  gates: { browse: { state: "unknown" }, three_mf: { state: "unknown" } },
};

beforeEach(() => vi.clearAllMocks());

it("shows unlinked state and both gate badges", () => {
  const w = mount(SiteAccountCard, { props: { account: view } });
  expect(w.text()).toContain("国内站");
  expect(w.text()).toContain("未关联");
  expect(w.findAll(".gate-badge")).toHaveLength(2);
  expect(w.find("[data-test=unlink]").exists()).toBe(false);
});

it("login opens viewer url in new tab", async () => {
  openLogin.mockResolvedValue({ viewer_url: "https://nas:9050" });
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  const w = mount(SiteAccountCard, { props: { account: view } });
  await w.find("[data-test=login]").trigger("click");
  await flushPromises();
  expect(openLogin).toHaveBeenCalledWith("cn");
  expect(open).toHaveBeenCalledWith(
    "https://nas:9050",
    "_blank",
    "noopener",
  );
});

it("login shows message when viewer_url is null", async () => {
  openLogin.mockResolvedValue({ viewer_url: null });
  const w = mount(SiteAccountCard, { props: { account: view } });
  await w.find("[data-test=login]").trigger("click");
  await flushPromises();
  expect(w.text()).toContain("未配置 CloakBrowser 公开地址");
});

it("check failure shows typed reason and action, not generic unavailable", async () => {
  checkAccount.mockRejectedValue(
    Object.assign(new Error("x"), { code: "network_error" }),
  );
  const w = mount(SiteAccountCard, { props: { account: view } });
  await w.find("[data-test=check]").trigger("click");
  await flushPromises();
  expect(w.text()).toContain("网络请求失败或超时");
  expect(w.text()).not.toContain("服务无法连接");
});

it("check success emits changed", async () => {
  checkAccount.mockResolvedValue({
    ...view,
    account: { display_name: "Maker" },
  });
  const w = mount(SiteAccountCard, { props: { account: view } });
  await w.find("[data-test=check]").trigger("click");
  await flushPromises();
  expect(w.emitted("changed")[0][0].account.display_name).toBe("Maker");
});

it("unlink button is shown when linked and emits changed", async () => {
  const linkedView = { ...view, account: { display_name: "Maker" } };
  unlinkAccount.mockResolvedValue(view);
  const w = mount(SiteAccountCard, { props: { account: linkedView } });
  expect(w.text()).toContain("Maker");
  await w.find("[data-test=unlink]").trigger("click");
  await flushPromises();
  expect(unlinkAccount).toHaveBeenCalledWith("cn");
  expect(w.emitted("changed")[0][0]).toEqual(view);
});
