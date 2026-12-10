import { describe, it, expect, vi, beforeEach } from "vitest";
import { listJobs, getJobCounts, getJob, cancelJob, retryJob } from "./jobs.js";

const ok = (body) =>
  Promise.resolve(
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
  );

beforeEach(() => {
  globalThis.fetch = vi.fn(() =>
    ok({ items: [], counts: {}, next_before_id: null }),
  );
});

describe("jobs api", () => {
  it("拼接筛选参数并忽略空值", async () => {
    await listJobs({ state: "failed", limit: 50, beforeId: 10, kind: "" });
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe("/api/jobs?state=failed&limit=50&before_id=10");
    expect((init?.method || "GET").toUpperCase()).toBe("GET");
  });

  it("listJobs 默认携带 limit=50 并按约定顺序拼接参数", async () => {
    await listJobs({
      beforeId: 99,
      site: "makerworld",
      kind: "sync",
      state: "queued",
    });
    const [url] = fetch.mock.calls[0];
    expect(url).toBe(
      "/api/jobs?state=queued&kind=sync&site=makerworld&limit=50&before_id=99",
    );
  });

  it("getJobCounts 请求 /api/jobs/counts", async () => {
    await getJobCounts();
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe("/api/jobs/counts");
    expect((init?.method || "GET").toUpperCase()).toBe("GET");
  });

  it("取消与重试使用 POST", async () => {
    await cancelJob(5);
    await retryJob(6);
    await getJob(7);
    expect(
      fetch.mock.calls.map(([u, i]) => [u, (i?.method || "GET").toUpperCase()]),
    ).toEqual([
      ["/api/jobs/5/cancel", "POST"],
      ["/api/jobs/6/retry", "POST"],
      ["/api/jobs/7", "GET"],
    ]);
  });

  it("错误响应保留 code", async () => {
    fetch.mockImplementationOnce(() =>
      Promise.resolve(
        new Response(
          JSON.stringify({
            error: {
              code: "job_state_conflict",
              message: "状态不允许",
              detail: {},
            },
          }),
          { status: 409, headers: { "content-type": "application/json" } },
        ),
      ),
    );
    await expect(retryJob(1)).rejects.toMatchObject({
      status: 409,
      code: "job_state_conflict",
      message: "状态不允许",
    });
  });
});
