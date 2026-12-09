import { mount, flushPromises } from "@vue/test-utils";
import { vi, expect, test, beforeEach } from "vitest";
import OrganizerPage from "./OrganizerPage.vue";
import * as api from "../api/localImport.js";
import * as jobsApi from "../api/jobs.js";
import * as libraryApi from "../api/library.js";

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(jobsApi, "listJobs").mockResolvedValue({ items: [] });
  vi.spyOn(libraryApi, "listModels").mockResolvedValue({ items: [] });
});

test("OrganizerPage triggers scanInbox on button click", async () => {
  const spy = vi.spyOn(api, "scanInbox").mockResolvedValue({ success: true, enqueued: [1] });
  const w = mount(OrganizerPage);
  await flushPromises();
  await w.find('[data-test="scan-inbox-btn"]').trigger("click");
  await flushPromises();
  expect(spy).toHaveBeenCalledTimes(1);
});

test("OrganizerPage uploads selected files and refreshes jobs", async () => {
  const uploadSpy = vi
    .spyOn(api, "uploadLocalFiles")
    .mockResolvedValue({ success: true, job_id: 9, file_count: 1 });
  const w = mount(OrganizerPage);
  await flushPromises();

  const file = new File(["data"], "demo.stl", { type: "application/octet-stream" });
  const input = w.find('[data-test="upload-files-input"]');
  Object.defineProperty(input.element, "files", { value: [file], configurable: true });
  await input.trigger("change");
  await w.find('[data-test="upload-submit-btn"]').trigger("click");
  await flushPromises();

  expect(uploadSpy).toHaveBeenCalledTimes(1);
  expect(uploadSpy.mock.calls[0][0]).toEqual([file]);
});

test("OrganizerPage merges selected local models", async () => {
  vi.spyOn(libraryApi, "listModels").mockResolvedValue({
    items: [
      { id: 1, title: "Target Model" },
      { id: 2, title: "Source Model" },
    ],
  });
  const mergeSpy = vi.spyOn(api, "mergeLocalModels").mockResolvedValue({ id: 1 });

  const w = mount(OrganizerPage);
  await flushPromises();

  await w.find('[data-test="merge-target-select"]').setValue("1");
  await w.find('[data-test="merge-source-2"]').setValue(true);
  await w.find('[data-test="merge-submit-btn"]').trigger("click");
  await flushPromises();

  expect(mergeSpy).toHaveBeenCalledWith("1", ["2"]);
});
