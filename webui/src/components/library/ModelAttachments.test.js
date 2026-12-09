import { mount, flushPromises } from "@vue/test-utils";
import { vi, it, expect, beforeEach } from "vitest";

vi.mock("../../api/library.js", () => ({
  uploadAttachment: vi.fn(),
  deleteAttachment: vi.fn(),
}));

import * as lib from "../../api/library.js";
import ModelAttachments from "./ModelAttachments.vue";

const items = [
  {
    id: 1,
    name: "src.pdf",
    category_label: "组装指南",
    origin: "source",
    download_url: "/d/1",
  },
  {
    id: 2,
    name: "mine.pdf",
    category_label: "附件文件",
    origin: "manual",
    download_url: "/d/2",
  },
];

beforeEach(() => {
  vi.clearAllMocks();
});

it("only manual attachments are deletable", async () => {
  lib.deleteAttachment.mockResolvedValue({ success: true });
  const w = mount(ModelAttachments, {
    props: { modelKey: 5, attachments: items },
  });
  const del = w.findAll('[data-test="delete-attachment"]');
  expect(del).toHaveLength(1);
  await del[0].trigger("click");
  await flushPromises();
  expect(lib.deleteAttachment).toHaveBeenCalledWith(5, 2);
  expect(w.emitted("changed")[0][0].map((a) => a.id)).toEqual([1]);
});

it("upload error shows code", async () => {
  lib.uploadAttachment.mockRejectedValue(
    Object.assign(new Error("上传文件过大"), { code: "attachment_too_large" }),
  );
  const w = mount(ModelAttachments, {
    props: { modelKey: 5, attachments: [] },
  });
  const input = w.find('input[type="file"]');
  Object.defineProperty(input.element, "files", {
    value: [new File(["x"], "a.pdf")],
  });
  await input.trigger("change");
  await w.find('[data-test="upload"]').trigger("click");
  await flushPromises();
  expect(w.find(".error-banner").text()).toContain("attachment_too_large");
});

it("uploads attachment and emits updated list", async () => {
  let resolveUpload;
  lib.uploadAttachment.mockImplementation(
    () =>
      new Promise((resolve) => {
        resolveUpload = resolve;
      }),
  );
  const w = mount(ModelAttachments, {
    props: { modelKey: 5, attachments: items },
  });
  const file = new File(["hello"], "guide.pdf");
  const input = w.find('input[type="file"]');
  Object.defineProperty(input.element, "files", { value: [file] });
  await input.trigger("change");
  await w.find('[data-test="upload-name"]').setValue("我的指南");
  await w.find('[data-test="upload-category"]').setValue("guide");

  const btn = w.find('[data-test="upload"]');
  await btn.trigger("click");
  expect(btn.attributes("disabled")).toBeDefined();
  expect(btn.text()).toContain("上传中");

  resolveUpload({
    id: 3,
    name: "我的指南",
    category: "guide",
    category_label: "组装指南",
    origin: "manual",
    download_url: "/d/3",
  });
  await flushPromises();

  expect(lib.uploadAttachment).toHaveBeenCalledWith(5, file, {
    name: "我的指南",
    category: "guide",
  });
  expect(w.emitted("changed")[0][0].map((a) => a.id)).toEqual([1, 2, 3]);
  expect(btn.text()).not.toContain("上传中");
});
