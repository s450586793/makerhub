import { it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
vi.mock("../api/system.js", () => ({ fetchLogs: vi.fn() }));
import { fetchLogs } from "../api/system.js";
import { ApiError } from "../api/client.js";
import LogsPage from "./LogsPage.vue";

const item = (id, msg) => ({
  id,
  ts: "2026-12-09T16:30:05+00:00",
  level: "info",
  scope: "auth",
  message: msg,
  fields: { k: id },
});

beforeEach(() => vi.clearAllMocks());

it("加载、展开字段、加载更多", async () => {
  fetchLogs
    .mockResolvedValueOnce({
      items: [item(3, "c"), item(2, "b")],
      next_before_id: 2,
      scopes: ["auth", "jobs"],
    })
    .mockResolvedValueOnce({
      items: [item(1, "a")],
      next_before_id: null,
      scopes: ["auth", "jobs"],
    });
  const w = mount(LogsPage);
  await flushPromises();
  expect(w.text()).toContain("2026/12/10 00:30:05");
  expect(w.findAll("tbody tr.logs__row")).toHaveLength(2);
  await w.find("tbody tr.logs__row").trigger("click");
  expect(w.text()).toContain('"k": 3');
  await w.find("button.logs__more").trigger("click");
  await flushPromises();
  expect(fetchLogs.mock.calls[1][0].before_id).toBe(2);
  expect(w.findAll("tbody tr.logs__row")).toHaveLength(3);
  expect(w.find("button.logs__more").exists()).toBe(false);
});

it("筛选变化重置列表并传参", async () => {
  fetchLogs.mockResolvedValue({ items: [], next_before_id: null, scopes: ["auth"] });
  const w = mount(LogsPage);
  await flushPromises();
  await w.find('select[aria-label="日志级别"]').setValue("warning");
  await flushPromises();
  const last = fetchLogs.mock.calls.at(-1)[0];
  expect(last.level).toBe("warning");
  expect(last.before_id).toBeUndefined();
});

it("失败时显示错误原因", async () => {
  fetchLogs.mockRejectedValue(
    new ApiError(0, "network_error", "无法连接到 MakerHub 服务", {}),
  );
  const w = mount(LogsPage);
  await flushPromises();
  expect(w.text()).toContain("无法连接到 MakerHub 服务");
});
