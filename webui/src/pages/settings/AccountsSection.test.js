import { mount, flushPromises } from "@vue/test-utils";
import { it, expect, vi, beforeEach } from "vitest";

vi.mock("../../api/accounts.js", () => ({ listAccounts: vi.fn() }));

import { listAccounts } from "../../api/accounts.js";
import AccountsSection from "./AccountsSection.vue";

beforeEach(() => vi.clearAllMocks());

it("renders one card per site from the API", async () => {
  listAccounts.mockResolvedValue({
    sites: [{ key: "cn" }, { key: "global" }, { key: "x" }],
  });
  const w = mount(AccountsSection, {
    global: {
      stubs: {
        SiteAccountCard: {
          props: ["account"],
          template: "<div class='card'>{{ account.key }}</div>",
        },
      },
    },
  });
  await flushPromises();
  expect(listAccounts).toHaveBeenCalledWith();
  expect(w.findAll(".card").map((c) => c.text())).toEqual([
    "cn",
    "global",
    "x",
  ]);
});
