import { test, expect } from "vitest";
import { mount } from "@vue/test-utils";
import SourceCard from "./SourceCard.vue";

const card = {
  subscription_id: 4,
  name: "Bob的收藏夹",
  kind: "favorites",
  site: "global",
  counts: { discovered: 6, archived: 5, missing: 1, removed: 0, expected_total: 6 },
  previews: ["/a.jpg", "/b.jpg", "/c.jpg", "/d.jpg"],
  last_error: null,
  enabled: true,
};

test("渲染计数与预览并 emit open", async () => {
  const w = mount(SourceCard, { props: { card } });
  expect(w.text()).toContain("收藏夹");
  expect(w.text()).toContain("5/6");
  expect(w.findAll("img")).toHaveLength(4);
  await w.trigger("click");
  expect(w.emitted("open")[0]).toEqual([4]);
});

test("渲染错误信息并在点击同步时仅 emit sync", async () => {
  const w = mount(SourceCard, {
    props: {
      card: {
        ...card,
        kind: "author",
        site: "cn",
        previews: ["/a.jpg", null],
        last_error: { code: "fetch_failed", message: "请求超时" },
      },
    },
  });
  expect(w.text()).toContain("作者");
  expect(w.text()).toContain("请求超时");
  expect(w.findAll("img")).toHaveLength(1);
  await w.get("[data-test=sync]").trigger("click");
  expect(w.emitted("sync")[0]).toEqual([4]);
  expect(w.emitted("open")).toBeUndefined();
});
