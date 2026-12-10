import { mount, flushPromises } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../api/client.js", () => ({ apiRequest: vi.fn() }));
vi.mock("../stores/events.js", () => ({
  subscribeEvents: vi.fn(() => () => {}),
}));

import { apiRequest } from "../api/client.js";
import { subscribeEvents } from "../stores/events.js";
import Page from "./RefreshPage.vue";

const overview = {
  config: { enabled: true, cron: "0 0 * * *", batch_size: 200 },
  next_run_at: "2026-12-10T16:00:00Z",
  counts: { queued: 3, running: 1, blocked: 2, failed_24h: 0, deleted_total: 7 },
  recent: [
    {
      job_id: 1,
      model_id: 5,
      title: "Benchy",
      site: "cn",
      state: "succeeded",
      result: { status: "source_deleted" },
      last_error_code: null,
      updated_at: "2026-12-10T00:00:00Z",
    },
    {
      job_id: 2,
      model_id: 6,
      title: "Cube",
      site: "global",
      state: "succeeded",
      result: {
        status: "updated",
        new_comments: 2,
        new_attachments: 1,
        new_instances: 3,
      },
      last_error_code: null,
      updated_at: "2026-12-10T01:00:00Z",
    },
    {
      job_id: 3,
      model_id: 7,
      title: "Missing404",
      site: "cn",
      state: "succeeded",
      result: { status: "not_found_unconfirmed" },
      last_error_code: null,
      updated_at: "2026-12-10T02:00:00Z",
    },
    {
      job_id: 4,
      model_id: 8,
      title: "Broken",
      site: "cn",
      state: "failed",
      result: null,
      last_error_code: "proxy_error",
      updated_at: "2026-12-10T03:00:00Z",
    },
  ],
};

beforeEach(() => {
  apiRequest.mockReset();
  subscribeEvents.mockClear();
});

describe("RefreshPage", () => {
  it("显示统计、结果映射、错误文案与下次运行（上海时区）", async () => {
    apiRequest.mockResolvedValueOnce(overview);
    const w = mount(Page, { global: { stubs: ["RouterLink"] } });
    await flushPromises();

    expect(w.get("[data-test=count-queued]").text()).toContain("3");
    expect(w.get("[data-test=count-running]").text()).toContain("1");
    expect(w.get("[data-test=count-blocked]").text()).toContain("2");
    expect(w.get("[data-test=count-failed-24h]").text()).toContain("0");
    expect(w.get("[data-test=count-deleted-total]").text()).toContain("7");

    expect(w.text()).toContain("源端已删除");
    expect(w.text()).toContain("已更新（+2 评论 / +1 附件 / +3 实例）");
    expect(w.text()).toContain("源端返回 404，未确认，下轮重查");
    expect(w.text()).toContain("代理连接失败");
    expect(w.text()).toContain("12-11 00:00");
    expect(subscribeEvents).toHaveBeenCalled();
  });

  it("保存配置与立即刷新", async () => {
    apiRequest.mockResolvedValueOnce(overview);
    const w = mount(Page, { global: { stubs: ["RouterLink"] } });
    await flushPromises();

    apiRequest.mockResolvedValueOnce({ enqueued: 200 });
    await w.get("[data-test=run-now]").trigger("click");
    await flushPromises();
    expect(apiRequest).toHaveBeenLastCalledWith("/api/source-refresh/run", {
      method: "POST",
    });

    await w.get("[data-test=batch-size]").setValue("500");
    apiRequest.mockResolvedValueOnce({
      config: { ...overview.config, batch_size: 500 },
      next_run_at: null,
    });
    await w.get("[data-test=save-config]").trigger("click");
    await flushPromises();
    expect(apiRequest).toHaveBeenLastCalledWith("/api/source-refresh/config", {
      method: "PUT",
      body: { enabled: true, cron: "0 0 * * *", batch_size: 500 },
    });
  });
});
