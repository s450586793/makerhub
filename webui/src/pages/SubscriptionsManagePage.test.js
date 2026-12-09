import { mount, flushPromises } from "@vue/test-utils";
import { beforeEach, expect, test, vi } from "vitest";

vi.mock("../api/client.js", () => ({ apiRequest: vi.fn() }));
vi.mock("../stores/events.js", () => ({
  subscribeEvents: vi.fn(() => vi.fn()),
}));

import { apiRequest } from "../api/client.js";
import { subscribeEvents } from "../stores/events.js";
import Page from "./SubscriptionsManagePage.vue";

const SITES = [
  { key: "cn", label: "国内站" },
  { key: "global", label: "国际站" },
];

const sub = {
  id: 1,
  name: "Bob 作者订阅",
  kind: "author",
  site: "global",
  url: "https://makerworld.com/@bob",
  cron: "0 */6 * * *",
  enabled: true,
  running: false,
  last_error: { code: "proxy_error", message: "代理连接失败" },
  counts: { discovered: 6, archived: 5, missing: 1, removed: 0, expected_total: 6 },
  next_run_at: null,
};

beforeEach(() => {
  apiRequest.mockReset();
  subscribeEvents.mockClear();
  subscribeEvents.mockReturnValue(vi.fn());
});

test("列表显示类型化错误并可手动同步", async () => {
  apiRequest.mockResolvedValueOnce({
    items: [sub],
    defaults: { cron: "0 */6 * * *", enabled: true, initialize_from_source: true },
    sites: SITES,
  });
  const w = mount(Page, { global: { stubs: ["RouterLink"] } });
  await flushPromises();
  expect(w.text()).toContain("代理连接失败");
  expect(w.text()).toContain("5/6");
  apiRequest.mockResolvedValueOnce({ job_id: 9 });
  await w.get("[data-test=sync-1]").trigger("click");
  expect(apiRequest).toHaveBeenLastCalledWith("/api/subscriptions/1/sync", { method: "POST" });
});

test("重复订阅显示中文提示", async () => {
  apiRequest.mockResolvedValueOnce({ items: [], defaults: {}, sites: SITES });
  const w = mount(Page, { global: { stubs: ["RouterLink"] } });
  await flushPromises();
  await w.get("[data-test=new-subscription]").trigger("click");
  await w.get("[data-test=url-input]").setValue("https://makerworld.com/@bob");
  apiRequest.mockRejectedValueOnce(Object.assign(new Error("dup"), { code: "subscription_duplicate" }));
  await w.get("[data-test=submit]").trigger("submit");
  await flushPromises();
  expect(w.text()).toContain("该来源已订阅");
});

test("关注导入调用接口", async () => {
  apiRequest.mockResolvedValueOnce({ items: [], defaults: {}, sites: SITES });
  const w = mount(Page, { global: { stubs: ["RouterLink"] } });
  await flushPromises();
  apiRequest.mockResolvedValueOnce({ job_id: 3 });
  await w.get("[data-test=import-cn]").trigger("click");
  expect(apiRequest).toHaveBeenLastCalledWith("/api/subscriptions/import-follows", {
    method: "POST",
    body: { site: "cn", kinds: ["authors", "favorites", "collections"] },
  });
});

test("挂载订阅 SSE 并在卸载时取消订阅", async () => {
  const unsubscribe = vi.fn();
  subscribeEvents.mockReturnValueOnce(unsubscribe);
  apiRequest.mockResolvedValueOnce({ items: [], defaults: {}, sites: SITES });
  const w = mount(Page, { global: { stubs: ["RouterLink"] } });
  await flushPromises();
  expect(subscribeEvents).toHaveBeenCalledWith(["subscriptions"], expect.any(Function));
  w.unmount();
  expect(unsubscribe).toHaveBeenCalledTimes(1);
});

test("删除订阅需要二次确认", async () => {
  apiRequest.mockResolvedValueOnce({
    items: [sub],
    defaults: { cron: "0 */6 * * *", enabled: true, initialize_from_source: true },
    sites: SITES,
  });
  const w = mount(Page, { global: { stubs: ["RouterLink"] } });
  await flushPromises();
  await w.get("[data-test=delete-1]").trigger("click");
  expect(apiRequest).toHaveBeenCalledTimes(1);
  apiRequest.mockResolvedValueOnce(null);
  apiRequest.mockResolvedValueOnce({ items: [], defaults: {}, sites: SITES });
  await w.get("[data-test=confirm-delete]").trigger("click");
  await flushPromises();
  expect(apiRequest).toHaveBeenCalledWith("/api/subscriptions/1", { method: "DELETE" });
});
