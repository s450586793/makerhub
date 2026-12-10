import { mount, flushPromises } from "@vue/test-utils";
import { vi, expect, test, beforeEach } from "vitest";
import LocalModelEditModal from "./LocalModelEditModal.vue";
import * as api from "../../api/localImport.js";

beforeEach(() => {
  vi.restoreAllMocks();
});

test("LocalModelEditModal saves title and emits saved", async () => {
  const spy = vi.spyOn(api, "updateLocalMetadata").mockResolvedValue({ id: 1, title: "Updated" });
  const w = mount(LocalModelEditModal, {
    props: { open: true, model: { id: 1, title: "Old", description_html: "", files: [], images: [] } },
  });
  await w.find('[data-test="edit-title-input"]').setValue("Updated");
  await w.find('[data-test="save-meta-btn"]').trigger("click");
  await flushPromises();
  expect(spy).toHaveBeenCalledWith(1, { title: "Updated", description: "" });
  expect(w.emitted("saved")).toBeTruthy();
});

test("LocalModelEditModal deletes file and sets cover image", async () => {
  const delFileSpy = vi.spyOn(api, "deleteLocalModelFile").mockResolvedValue({ success: true });
  const coverSpy = vi.spyOn(api, "setLocalCoverImage").mockResolvedValue({ id: 1, cover_rel: "images/a.png" });
  const w = mount(LocalModelEditModal, {
    props: {
      open: true,
      model: {
        id: 1,
        title: "Old",
        description_html: "",
        files: [{ id: 10, name: "part.stl", kind: "stl", size: 1024 }],
        gallery: [{ id: 20, url: "/archive/local/1/images/a.png", kind: "design" }],
      },
    },
  });

  await w.find('[data-test="delete-file-10"]').trigger("click");
  await flushPromises();
  expect(delFileSpy).toHaveBeenCalledWith(1, 10);

  await w.find('[data-test="set-cover-0"]').trigger("click");
  await flushPromises();
  expect(coverSpy).toHaveBeenCalledWith(1, "images/a.png");
});
