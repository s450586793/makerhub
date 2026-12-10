import { mount, flushPromises } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";
import { vi, it, expect, beforeEach } from "vitest";

vi.mock("../api/library.js", async (orig) => ({
  ...(await orig()),
  listModels: vi.fn(),
  setFlag: vi.fn(),
  softDelete: vi.fn(),
  listTags: vi.fn(() => Promise.resolve({ items: [] })),
  listAuthors: vi.fn(() => Promise.resolve({ items: [] })),
}));

import * as lib from "../api/library.js";
import ModelsPage from "./ModelsPage.vue";
import ModelFilterBar from "../components/library/ModelFilterBar.vue";

const card = (id, extra = {}) => ({
  id,
  detail_path: `/models/${id}`,
  title: `M${id}`,
  author: { name: "a" },
  stats: {},
  flags: {
    favorite: false,
    printed: false,
    deleted: false,
    source_deleted: false,
  },
  missing_3mf_count: 0,
  ...extra,
});

const page = (items, more = false) => ({
  items,
  count: items.length,
  filtered_total: 3,
  total: 3,
  has_more: more,
  source_counts: { all: 3, cn: 3, global: 0, local: 0 },
});

async function mountAt(url) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/models", component: ModelsPage },
      { path: "/models/:key(.*)", component: { template: "<div/>" } },
    ],
  });
  router.push(url);
  await router.isReady();
  const w = mount(ModelsPage, { global: { plugins: [router] } });
  await flushPromises();
  return { w, router };
}

beforeEach(() => vi.clearAllMocks());

it("loads with query filters", async () => {
  lib.listModels.mockResolvedValue(page([card(1)]));
  await mountAt("/models?q=龙&status=favorite");
  expect(lib.listModels).toHaveBeenCalledWith(
    expect.objectContaining({
      q: "龙",
      favorite: true,
      page: 1,
      page_size: 48,
    }),
  );
});

it("load more appends next page", async () => {
  lib.listModels
    .mockResolvedValueOnce(page([card(1), card(2)], true))
    .mockResolvedValueOnce(page([card(3)]));
  const { w } = await mountAt("/models");
  await w.find('[data-test="load-more"]').trigger("click");
  await flushPromises();
  expect(lib.listModels.mock.calls[1][0].page).toBe(2);
  expect(w.findAll(".model-card")).toHaveLength(3);
  expect(w.find('[data-test="load-more"]').exists()).toBe(false);
});

it("reverts flag on failure and shows error", async () => {
  lib.listModels.mockResolvedValue(page([card(1)]));
  lib.setFlag.mockRejectedValue(
    Object.assign(new Error("模型不存在"), { code: "model_not_found" }),
  );
  const { w } = await mountAt("/models");
  await w.find('[data-test="flag-favorite"]').trigger("click");
  await flushPromises();
  expect(
    w.find('[data-test="flag-favorite"]').attributes("aria-pressed"),
  ).toBe("false");
  expect(w.find(".error-banner").text()).toContain("model_not_found");
});

it("bulk soft delete removes cards", async () => {
  lib.listModels.mockResolvedValue(page([card(1), card(2)]));
  lib.softDelete.mockResolvedValue({ soft_deleted: ["1"], skipped: [] });
  const { w } = await mountAt("/models");
  await w.find('[data-test="toggle-select"]').trigger("click");
  expect(
    w.find('[data-test="delete-selected"]').attributes("disabled"),
  ).toBeDefined();
  await w.findAll('[data-test="select"]')[0].setValue(true);
  expect(
    w.find('[data-test="delete-selected"]').attributes("disabled"),
  ).toBeUndefined();
  await w.find('[data-test="delete-selected"]').trigger("click");
  await flushPromises();
  expect(lib.softDelete).toHaveBeenCalledWith([1]);
  expect(w.findAll(".model-card")).toHaveLength(1);
});

it("filter change updates url", async () => {
  lib.listModels.mockResolvedValue(page([]));
  const { w, router } = await mountAt("/models");
  w.findComponent(ModelFilterBar).vm.$emit("update:modelValue", {
    q: "",
    source: "cn",
    tag: "",
    author: "",
    status: "",
    sort: "likes",
  });
  await flushPromises();
  expect(router.currentRoute.value.query).toEqual({
    source: "cn",
    sort: "likes",
  });
  expect(w.text()).toContain("没有匹配的模型");
});

it("restore removes deleted card in deleted view", async () => {
  lib.listModels.mockResolvedValue(
    page([card(1, { flags: { favorite: false, printed: false, deleted: true, source_deleted: false } })]),
  );
  lib.setFlag.mockResolvedValue({ ok: true });
  const { w } = await mountAt("/models?status=deleted");
  await w.find('[data-test="restore"]').trigger("click");
  await flushPromises();
  expect(lib.setFlag).toHaveBeenCalledWith(1, "deleted", false);
  expect(w.findAll(".model-card")).toHaveLength(0);
});

it("shows error banner with retry on load failure", async () => {
  lib.listModels
    .mockRejectedValueOnce(Object.assign(new Error("服务异常"), { code: "server_error" }))
    .mockResolvedValueOnce(page([card(1)]));
  const { w } = await mountAt("/models");
  expect(w.find(".error-banner").text()).toContain("服务异常");
  expect(w.find(".error-banner").text()).toContain("server_error");
  await w.find('[data-test="retry-load"]').trigger("click");
  await flushPromises();
  expect(w.find(".error-banner").exists()).toBe(false);
  expect(w.findAll(".model-card")).toHaveLength(1);
});
