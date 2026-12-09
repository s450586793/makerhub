import { test, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";

const pushMock = vi.fn();
vi.mock("vue-router", () => ({
  RouterLink: {
    props: ["to"],
    template: '<a :href="to"><slot /></a>',
  },
  useRouter: () => ({ push: pushMock }),
}));

vi.mock("../api/subscriptions.js", () => ({
  listSourceCards: vi.fn(),
  syncSubscription: vi.fn(),
}));

vi.mock("../stores/events.js", () => ({
  subscribeEvents: vi.fn(() => vi.fn()),
}));

import { listSourceCards, syncSubscription } from "../api/subscriptions.js";
import { subscribeEvents } from "../stores/events.js";
import SourceLibraryPage from "./SourceLibraryPage.vue";

beforeEach(() => {
  pushMock.mockReset();
  listSourceCards.mockReset();
  syncSubscription.mockReset();
  subscribeEvents.mockClear();
  subscribeEvents.mockReturnValue(vi.fn());
});

test("渲染来源卡片、支持排序切换与订阅管理入口", async () => {
  listSourceCards.mockResolvedValue({
    cards: [
      {
        subscription_id: 4,
        name: "Bob的收藏夹",
        kind: "favorites",
        site: "global",
        counts: { discovered: 6, archived: 5, missing: 1, removed: 0 },
        previews: ["/a.jpg"],
        last_error: null,
        enabled: true,
      },
    ],
  });

  const w = mount(SourceLibraryPage);
  await flushPromises();

  expect(listSourceCards).toHaveBeenCalledWith("recent");
  expect(subscribeEvents).toHaveBeenCalledWith(["subscriptions"], expect.any(Function));
  expect(w.get('[data-test="manage-link"]').attributes("href")).toBe("/subscriptions/manage");
  expect(w.text()).toContain("Bob的收藏夹");

  await w.get('[data-test="sort-models"]').trigger("click");
  await flushPromises();
  expect(listSourceCards).toHaveBeenLastCalledWith("models");

  await w.get('[data-test="sync"]').trigger("click");
  await flushPromises();
  expect(syncSubscription).toHaveBeenCalledWith(4);
});
