import { describe, it, expect, vi, beforeEach } from "vitest";
import { apiRequest, ApiError } from "./client.js";

const json = (status, body) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

describe("apiRequest", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.history.replaceState({}, "", "/settings?tab=1");
  });

  it("编码 JSON body 并返回数据", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(json(200, { ok: true }));
    await expect(
      apiRequest("/api/x", { method: "POST", body: { a: 1 } }),
    ).resolves.toEqual({ ok: true });
    const [, init] = fetchMock.mock.calls[0];
    expect(init.body).toBe('{"a":1}');
    expect(init.headers.get("Content-Type")).toBe("application/json");
    expect(init.headers.get("Accept")).toBe("application/json");
  });

  it("把后端错误转成 ApiError", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      json(429, {
        error: {
          code: "login_rate_limited",
          message: "稍后再试",
          detail: { retry_after_s: 30 },
        },
      }),
    );
    const err = await apiRequest("/api/auth/login", {
      method: "POST",
      body: {},
      redirectOn401: false,
    }).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect([err.status, err.code, err.message, err.detail.retry_after_s]).toEqual([
      429,
      "login_rate_limited",
      "稍后再试",
      30,
    ]);
  });

  it("HTML 响应报 unexpected_response", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response("<html>502</html>", {
        status: 502,
        headers: { "Content-Type": "text/html" },
      }),
    );
    const err = await apiRequest("/api/x").catch((e) => e);
    expect([err.status, err.code]).toEqual([502, "unexpected_response"]);
  });

  it("网络失败报 network_error", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(
      new TypeError("Failed to fetch"),
    );
    const err = await apiRequest("/api/x").catch((e) => e);
    expect([err.status, err.code]).toEqual([0, "network_error"]);
  });

  it("401 跳转登录并带 next", async () => {
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({
      ...window.location,
      pathname: "/settings",
      search: "?tab=1",
      assign,
    });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      json(401, {
        error: { code: "auth_required", message: "请先登录。", detail: {} },
      }),
    );
    await apiRequest("/api/logs").catch(() => {});
    expect(assign).toHaveBeenCalledWith("/login?next=%2Fsettings%3Ftab%3D1");
  });

  it("204 返回 null", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(null, { status: 204 }),
    );
    await expect(apiRequest("/api/x", { method: "DELETE" })).resolves.toBeNull();
  });
});
