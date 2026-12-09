import { describe, it, expect, vi, beforeEach } from "vitest";
import { createMemoryHistory } from "vue-router";

vi.mock("./api/auth.js", () => ({ fetchMe: vi.fn() }));
import { fetchMe } from "./api/auth.js";
import { createAppRouter, safeNext } from "./router.js";
import { clearSession } from "./stores/session.js";

describe("safeNext", () => {
  it.each([
    ["/logs", "/logs"],
    ["//evil.com", "/"],
    ["https://evil.com", "/"],
    [undefined, "/"],
  ])("%s → %s", (v, e) => {
    expect(safeNext(v)).toBe(e);
  });
});

describe("守卫", () => {
  beforeEach(() => {
    clearSession();
  });

  it("未登录访问私有页跳登录并带 next", async () => {
    fetchMe.mockResolvedValue({ authenticated: false });
    const router = createAppRouter(createMemoryHistory());
    await router.push("/logs");
    expect(router.currentRoute.value.path).toBe("/login");
    expect(router.currentRoute.value.query.next).toBe("/logs");
  });

  it("已登录访问登录页跳到 next", async () => {
    fetchMe.mockResolvedValue({
      authenticated: true,
      username: "admin",
      display_name: "",
      version: "v1",
    });
    const router = createAppRouter(createMemoryHistory());
    await router.push("/login?next=/settings");
    expect(router.currentRoute.value.path).toBe("/settings");
  });
});
