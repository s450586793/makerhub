import { it, expect, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";

vi.mock("../api/auth.js", () => ({ login: vi.fn(), fetchMe: vi.fn() }));
import { login, fetchMe } from "../api/auth.js";
import { ApiError } from "../api/client.js";
import LoginPage from "./LoginPage.vue";

async function setup(path = "/login?next=/logs") {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/login", component: LoginPage },
      { path: "/:p(.*)*", component: { template: "<div/>" } },
    ],
  });
  await router.push(path);
  const wrapper = mount(LoginPage, { global: { plugins: [router] } });
  return { wrapper, router };
}

it("登录成功跳转到 next", async () => {
  login.mockResolvedValue({ username: "admin" });
  fetchMe.mockResolvedValue({ authenticated: true, username: "admin" });
  const { wrapper, router } = await setup();
  await wrapper.find('input[type="password"]').setValue("correct-horse-battery");
  await wrapper.find("form").trigger("submit");
  await flushPromises();
  expect(login).toHaveBeenCalledWith("admin", "correct-horse-battery");
  expect(router.currentRoute.value.path).toBe("/logs");
});

it("限流时显示剩余秒数", async () => {
  login.mockRejectedValue(
    new ApiError(429, "login_rate_limited", "x", { retry_after_s: 42 }),
  );
  const { wrapper } = await setup();
  await wrapper.find('input[type="password"]').setValue("x");
  await wrapper.find("form").trigger("submit");
  await flushPromises();
  expect(wrapper.text()).toContain("请 42 秒后再试");
});
