import { mount, flushPromises } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";
import { vi, it, expect, beforeEach } from "vitest";

vi.mock("../api/library.js", async (orig) => ({
  ...(await orig()),
  getModel: vi.fn(),
  setFlag: vi.fn(),
  createBambuLink: vi.fn(),
}));
vi.mock("../api/refresh.js", () => ({
  refreshModel: vi.fn(),
}));

import * as lib from "../api/library.js";
import * as refreshApi from "../api/refresh.js";
import ModelDetailPage from "./ModelDetailPage.vue";

const makeDetail = (overrides = {}) => ({
  id: 5,
  title: "Benchy",
  author: { name: "Ann" },
  sources: [{ url: "https://x/1", site_label: "国内" }],
  flags: {
    favorite: false,
    printed: false,
    deleted: true,
    source_deleted: false,
  },
  gallery: [],
  files: [],
  instances: [],
  attachments: [],
  description_html: "<p>desc</p>",
  show_comments: false,
  comments_total: 0,
  ...overrides,
});

async function mountAt(url) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/models", component: { template: "<div/>" } },
      { path: "/models/:key(.*)", component: ModelDetailPage },
    ],
  });
  router.push(url);
  await router.isReady();
  const w = mount(ModelDetailPage, { global: { plugins: [router] } });
  await flushPromises();
  return w;
}

beforeEach(() => {
  vi.clearAllMocks();
});

it("loads legacy key with slash and renders deleted banner", async () => {
  lib.getModel.mockResolvedValue(makeDetail());
  const w = await mountAt("/models/local/abc");
  expect(lib.getModel).toHaveBeenCalledWith("local/abc");
  expect(w.text()).toContain("已在 MakerHub 删除");
  expect(w.find('a[href="/api/models/5/download-all"]').exists()).toBe(true);
  expect(w.find('[data-test="attachments-slot"]').exists()).toBe(true);
  expect(w.find('[data-test="comments-slot"]').exists()).toBe(false);
  expect(w.html()).toContain("<p>desc</p>");
});

it("restore calls setFlag deleted=false", async () => {
  lib.getModel.mockResolvedValue(makeDetail());
  lib.setFlag.mockResolvedValue({});
  const w = await mountAt("/models/5");
  await w.find('[data-test="restore"]').trigger("click");
  await flushPromises();
  expect(lib.setFlag).toHaveBeenCalledWith(5, "deleted", false);
  expect(w.text()).not.toContain("已在 MakerHub 删除");
});

it("toggles favorite optimistically and rolls back on failure", async () => {
  lib.getModel.mockResolvedValue(
    makeDetail({
      flags: { favorite: false, printed: false, deleted: false, source_deleted: false },
    }),
  );
  lib.setFlag.mockRejectedValueOnce(new Error("boom"));
  const w = await mountAt("/models/5");
  const btn = w.find('[data-test="flag-favorite"]');
  await btn.trigger("click");
  await flushPromises();
  expect(lib.setFlag).toHaveBeenCalledWith(5, "favorite", true);
  expect(btn.attributes("aria-pressed")).toBe("false");
  expect(w.find(".error-banner").exists()).toBe(true);
});

it("opens bambu studio link and shows error on failure", async () => {
  lib.getModel.mockResolvedValue(
    makeDetail({
      flags: { favorite: false, printed: false, deleted: false, source_deleted: false },
      files: [
        {
          id: 11,
          kind: "3mf",
          name: "benchy.3mf",
          size: 1024,
          state: "present",
          instance_id: null,
          download_url: "/api/models/5/files/11",
        },
      ],
      show_comments: true,
    }),
  );
  lib.createBambuLink.mockRejectedValueOnce(new Error("link failed"));
  const w = await mountAt("/models/5");
  expect(w.find('[data-test="comments-slot"]').exists()).toBe(true);
  await w.find('[data-test="open-bambu"]').trigger("click");
  await flushPromises();
  expect(lib.createBambuLink).toHaveBeenCalledWith(5, 11);
  expect(w.find(".error-banner").text()).toContain("link failed");
});

it("shows not found state", async () => {
  lib.getModel.mockRejectedValue(
    Object.assign(new Error("x"), { status: 404, code: "model_not_found" }),
  );
  const w = await mountAt("/models/999");
  expect(w.text()).toContain("模型不存在");
});

it("refreshes source and shows toast", async () => {
  lib.getModel.mockResolvedValue(
    makeDetail({
      flags: { favorite: false, printed: false, deleted: false, source_deleted: false },
    }),
  );
  refreshApi.refreshModel.mockResolvedValueOnce({ job_ids: [10] });
  const w = await mountAt("/models/5");
  await w.find('[data-test="refresh-source"]').trigger("click");
  await flushPromises();
  expect(refreshApi.refreshModel).toHaveBeenCalledWith(5);
  expect(w.find('[data-test="refresh-toast"]').text()).toContain("已加入刷新队列");
});

it("shows edit button only for local models and opens modal", async () => {
  lib.getModel.mockResolvedValueOnce(makeDetail({ origin: "makerworld" }));
  const w1 = await mountAt("/models/5");
  expect(w1.find('[data-test="edit-local-model"]').exists()).toBe(false);

  lib.getModel.mockResolvedValueOnce(makeDetail({ origin: "local" }));
  const w2 = await mountAt("/models/5");
  const btn = w2.find('[data-test="edit-local-model"]');
  expect(btn.exists()).toBe(true);
  await btn.trigger("click");
  await flushPromises();
  expect(w2.find('[data-test="edit-title-input"]').exists()).toBe(true);
});
