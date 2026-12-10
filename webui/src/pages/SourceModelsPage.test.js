import { test, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";

vi.mock("../api/client.js", () => ({ apiRequest: vi.fn() }));
vi.mock("vue-router", () => ({ useRoute: () => ({ params: { id: "4" } }) }));

import { apiRequest } from "../api/client.js";
import Page from "./SourceModelsPage.vue";

beforeEach(() => {
  apiRequest.mockReset();
});

test("按状态筛选请求接口且移除条目不显示为源端删除", async () => {
  apiRequest.mockResolvedValue({
    subscription: { id: 4, name: "Bob" },
    total: 1,
    page: 1,
    page_size: 48,
    items: [
      {
        position: 0,
        source_model_id: "6",
        url: "https://makerworld.com/en/models/6",
        archived: false,
        removed: true,
        baseline: false,
        model: null,
      },
    ],
  });
  const w = mount(Page, { global: { stubs: ["ModelCard", "RouterLink"] } });
  await flushPromises();
  expect(apiRequest).toHaveBeenCalledWith(
    "/api/source-library/sources/4?page=1&page_size=48&state=all",
    expect.anything(),
  );
  expect(w.text()).toContain("已从来源移除");
  expect(w.text()).not.toContain("源端删除");
  await w.get("[data-test=state-missing]").trigger("click");
  await flushPromises();
  expect(apiRequest).toHaveBeenLastCalledWith(
    "/api/source-library/sources/4?page=1&page_size=48&state=missing",
    expect.anything(),
  );
});

test("已归档条目渲染 ModelCard 且未归档条目显示等待归档占位行", async () => {
  apiRequest.mockResolvedValue({
    subscription: { id: 4, name: "Bob" },
    total: 2,
    page: 1,
    page_size: 48,
    items: [
      {
        position: 0,
        source_model_id: "101",
        url: "https://makerworld.com/en/models/101",
        archived: true,
        removed: false,
        baseline: false,
        model: { id: 101, title: "已归档模型", detail_path: "/models/global/101" },
      },
      {
        position: 1,
        source_model_id: "102",
        url: "https://makerworld.com/en/models/102",
        archived: false,
        removed: false,
        baseline: false,
        model: null,
      },
    ],
  });
  const w = mount(Page, {
    global: {
      stubs: {
        RouterLink: true,
        ModelCard: {
          props: ["model"],
          template: '<div class="model-card-stub">{{ model.title }}</div>',
        },
      },
    },
  });
  await flushPromises();
  expect(w.find(".model-card-stub").text()).toBe("已归档模型");
  expect(w.text()).toContain("等待归档");
  const link = w.get('a[href="https://makerworld.com/en/models/102"]');
  expect(link.exists()).toBe(true);
});
