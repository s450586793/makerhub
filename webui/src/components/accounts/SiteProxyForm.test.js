import { mount, flushPromises } from "@vue/test-utils";
import { it, expect, vi, beforeEach } from "vitest";

vi.mock("../../api/accounts.js", () => ({
  saveProxy: vi.fn(),
  testProxy: vi.fn(),
}));

import { saveProxy, testProxy } from "../../api/accounts.js";
import SiteProxyForm from "./SiteProxyForm.vue";

beforeEach(() => vi.clearAllMocks());

it("save sends trimmed value and emits saved", async () => {
  saveProxy.mockResolvedValue({ site: { key: "cn" }, apply_error: null });
  const w = mount(SiteProxyForm, {
    props: { site: "cn", configured: false, display: null },
  });
  await w.find("input").setValue(" http://h:7890 ");
  await w.find("[data-test=save]").trigger("click");
  await flushPromises();
  expect(saveProxy).toHaveBeenCalledWith("cn", "http://h:7890");
  expect(w.emitted("saved")[0][0]).toEqual({ key: "cn" });
});

it("direct button clears proxy with null", async () => {
  saveProxy.mockResolvedValue({ site: { key: "cn" }, apply_error: null });
  const w = mount(SiteProxyForm, {
    props: { site: "cn", configured: true, display: "http://u:***@h:1" },
  });
  await w.find("[data-test=direct]").trigger("click");
  await flushPromises();
  expect(saveProxy).toHaveBeenCalledWith("cn", null);
});

it("test shows typed reason", async () => {
  testProxy.mockResolvedValue({
    ok: false,
    code: "proxy_error",
    elapsed_ms: 10,
    status: null,
  });
  const w = mount(SiteProxyForm, {
    props: { site: "global", configured: false, display: null },
  });
  await w.find("input").setValue("http://h:1");
  await w.find("[data-test=test]").trigger("click");
  await flushPromises();
  expect(w.text()).toContain("代理连接失败");
});

it("test success shows elapsed_ms", async () => {
  testProxy.mockResolvedValue({
    ok: true,
    code: null,
    elapsed_ms: 42,
    status: 200,
  });
  const w = mount(SiteProxyForm, {
    props: { site: "global", configured: false, display: null },
  });
  await w.find("input").setValue("http://h:1");
  await w.find("[data-test=test]").trigger("click");
  await flushPromises();
  expect(w.text()).toContain("代理可用（42 ms）");
});

it("apply_error after save is shown", async () => {
  saveProxy.mockResolvedValue({
    site: { key: "cn" },
    apply_error: { code: "browser_unavailable" },
  });
  const w = mount(SiteProxyForm, {
    props: { site: "cn", configured: false, display: null },
  });
  await w.find("input").setValue("http://h:1");
  await w.find("[data-test=save]").trigger("click");
  await flushPromises();
  expect(w.text()).toContain("CloakBrowser 服务无法连接");
});
