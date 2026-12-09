import { mount, flushPromises } from "@vue/test-utils";
import { vi, expect, test, beforeEach } from "vitest";
import ShareDialog from "./ShareDialog.vue";
import * as api from "../../api/sharing.js";

beforeEach(() => {
  vi.restoreAllMocks();
});

test("ShareDialog previews and imports share code", async () => {
  vi.spyOn(api, "previewShareImport").mockResolvedValue({
    success: true,
    can_import: true,
    duplicate_count: 0,
    duplicates: [],
    manifest: {
      share_id: "s1",
      model_count: 1,
      file_count: 1,
      models: [{ title: "测试", file_count: 1 }],
    },
  });
  const importSpy = vi
    .spyOn(api, "importShare")
    .mockResolvedValue({ success: true, imported: [{ title: "测试" }] });

  const w = mount(ShareDialog, {
    props: { open: true, mode: "receive", modelKeys: [] },
  });
  await w.find('[data-test="share-code-input"]').setValue("MH3.dummy");
  await w.find('[data-test="preview-share-btn"]').trigger("click");
  await flushPromises();
  expect(w.text()).toContain("测试");

  await w.find('[data-test="import-share-btn"]').trigger("click");
  await flushPromises();
  expect(importSpy).toHaveBeenCalledWith("MH3.dummy");
  expect(w.emitted("imported")).toBeTruthy();
});

test("ShareDialog creates share code for selected models", async () => {
  const createSpy = vi.spyOn(api, "createShare").mockResolvedValue({
    success: true,
    share_id: "s2",
    share_code: "MH3.created123",
    expires_at: "2026-12-17T00:00:00",
    model_count: 1,
    file_count: 3,
  });

  const w = mount(ShareDialog, {
    props: { open: true, mode: "create", modelKeys: ["42"] },
  });
  await w.find('[data-test="create-share-btn"]').trigger("click");
  await flushPromises();

  expect(createSpy).toHaveBeenCalledWith(
    ["42"],
    expect.objectContaining({
      expires_days: 7,
      include_images: true,
      include_model_files: true,
    }),
  );
  expect(w.text()).toContain("MH3.created123");
});
