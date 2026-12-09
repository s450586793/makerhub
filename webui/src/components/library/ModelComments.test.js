import { mount, flushPromises } from "@vue/test-utils";
import { vi, it, expect, beforeEach } from "vitest";

vi.mock("../../api/library.js", () => ({
  listComments: vi.fn(),
}));

import * as lib from "../../api/library.js";
import ModelComments from "./ModelComments.vue";

beforeEach(() => {
  vi.clearAllMocks();
});

it("pages comments and renders replies as text", async () => {
  lib.listComments
    .mockResolvedValueOnce({
      items: [
        {
          id: 1,
          author: { name: "A" },
          content: "<b>x</b>",
          commented_at: "2026-01-01T00:00:00Z",
          images: [],
          replies: [
            {
              id: 2,
              author: { name: "B" },
              content: "re",
              replies: [],
              images: [],
            },
          ],
        },
      ],
      next_offset: 20,
      total: 21,
    })
    .mockResolvedValueOnce({
      items: [
        {
          id: 3,
          author: { name: "C" },
          content: "last",
          images: [],
          replies: [],
        },
      ],
      next_offset: null,
      total: 21,
    });
  const w = mount(ModelComments, { props: { modelKey: 5, total: 21 } });
  await flushPromises();
  expect(lib.listComments).toHaveBeenCalledWith(5, 0, 20);
  expect(w.html()).toContain("&lt;b&gt;x&lt;/b&gt;");
  expect(w.text()).toContain("2026-01-01 08:00");
  expect(w.text()).toContain("re");
  await w.find('[data-test="more-comments"]').trigger("click");
  await flushPromises();
  expect(lib.listComments).toHaveBeenLastCalledWith(5, 20, 20);
  expect(w.find('[data-test="more-comments"]').exists()).toBe(false);
  expect(w.text()).toContain("last");
});
