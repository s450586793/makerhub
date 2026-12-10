import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount } from "@vue/test-utils";

vi.mock("../../api/library.js", async (orig) => ({
  ...(await orig()),
  listTags: vi.fn(() => Promise.resolve({ items: ["pla", "petg"] })),
  listAuthors: vi.fn(() => Promise.resolve({ items: ["Ann"] })),
}));

import { listTags, listAuthors } from "../../api/library.js";
import ModelFilterBar from "./ModelFilterBar.vue";

const value = {
  q: "",
  source: "all",
  tag: "",
  author: "",
  status: "",
  sort: "collectDate",
};

describe("ModelFilterBar", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    listTags.mockClear();
    listAuthors.mockClear();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("emits update on enter in search", async () => {
    const w = mount(ModelFilterBar, {
      props: {
        modelValue: value,
        sourceCounts: { all: 3, cn: 2, global: 1, local: 0 },
      },
    });
    await w.find('input[aria-label="搜索模型"]').setValue("龙");
    await w.find('input[aria-label="搜索模型"]').trigger("keydown.enter");
    expect(w.emitted("update:modelValue")[0][0]).toMatchObject({ q: "龙" });
    expect(w.find('select[aria-label="来源筛选"]').text()).toContain("(2)");
  });

  it("emits update on search blur", async () => {
    const w = mount(ModelFilterBar, {
      props: { modelValue: value },
    });
    const input = w.find('input[aria-label="搜索模型"]');
    await input.setValue("benchy");
    await input.trigger("blur");
    expect(w.emitted("update:modelValue")[0][0]).toMatchObject({ q: "benchy" });
  });

  it("debounces tag and author datalist queries by 250ms", async () => {
    const w = mount(ModelFilterBar, {
      props: { modelValue: value },
    });

    await w.find('input[aria-label="标签筛选"]').setValue("pl");
    expect(listTags).not.toHaveBeenCalled();
    vi.advanceTimersByTime(250);
    await Promise.resolve();
    expect(listTags).toHaveBeenCalledWith("pl");

    await w.find('input[aria-label="作者筛选"]').setValue("An");
    expect(listAuthors).not.toHaveBeenCalled();
    vi.advanceTimersByTime(250);
    await Promise.resolve();
    expect(listAuthors).toHaveBeenCalledWith("An");
  });

  it("reset emits reset", async () => {
    const w = mount(ModelFilterBar, { props: { modelValue: value } });
    await w.find('[data-test="reset"]').trigger("click");
    expect(w.emitted("reset")).toHaveLength(1);
  });
});
