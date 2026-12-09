import { describe, it, expect } from "vitest";
import { mount, RouterLinkStub } from "@vue/test-utils";
import ModelCard from "./ModelCard.vue";

const base = {
  id: 1,
  detail_path: "/models/1",
  title: "Benchy",
  source_label: "MakerWorld 国内",
  author: { name: "Ann" },
  cover_url: null,
  stats: { downloads: 3, likes: 2, prints: 1 },
  flags: {
    favorite: false,
    printed: true,
    deleted: false,
    source_deleted: true,
  },
  missing_3mf_count: 2,
};

const opts = { global: { stubs: { RouterLink: RouterLinkStub } } };

describe("ModelCard", () => {
  it("renders placeholder, badges and link", () => {
    const w = mount(ModelCard, { props: { model: base }, ...opts });
    expect(w.find(".model-card__placeholder").exists()).toBe(true);
    expect(w.find(".model-card__placeholder").text()).toBe("B");
    expect(w.findComponent(RouterLinkStub).props("to")).toBe("/models/1");
    expect(w.text()).toContain("缺 3MF");
    expect(w.text()).toContain("源端已删除");
    expect(w.text()).toContain("Ann");
    expect(w.text()).toContain("MakerWorld 国内");
  });

  it("renders cover image when cover_url is provided", () => {
    const w = mount(ModelCard, {
      props: { model: { ...base, cover_url: "/media/cover.jpg" } },
      ...opts,
    });
    const img = w.find("img");
    expect(img.exists()).toBe(true);
    expect(img.attributes("src")).toBe("/media/cover.jpg");
    expect(img.attributes("loading")).toBe("lazy");
  });

  it("emits toggle-flag with inverted value and respects busy", async () => {
    const w = mount(ModelCard, { props: { model: base }, ...opts });
    const printedBtn = w.find('[data-test="flag-printed"]');
    expect(printedBtn.attributes("aria-pressed")).toBe("true");
    await printedBtn.trigger("click");
    expect(w.emitted("toggle-flag")[0]).toEqual(["printed", false]);

    const busyW = mount(ModelCard, {
      props: { model: base, busy: true },
      ...opts,
    });
    expect(busyW.find('[data-test="flag-favorite"]').attributes("disabled")).toBeDefined();
    expect(busyW.find('[data-test="flag-printed"]').attributes("disabled")).toBeDefined();
  });

  it("deleted card only offers restore", async () => {
    const w = mount(ModelCard, {
      props: { model: { ...base, flags: { ...base.flags, deleted: true } } },
      ...opts,
    });
    expect(w.find('[data-test="flag-favorite"]').exists()).toBe(false);
    expect(w.find('[data-test="flag-printed"]').exists()).toBe(false);
    await w.find('[data-test="restore"]').trigger("click");
    expect(w.emitted("restore")).toHaveLength(1);
  });

  it("emits select when selectable checkbox changes", async () => {
    const w = mount(ModelCard, {
      props: { model: base, selectable: true, selected: false },
      ...opts,
    });
    const checkbox = w.find('input[type="checkbox"]');
    expect(checkbox.exists()).toBe(true);
    await checkbox.setValue(true);
    expect(w.emitted("select")[0]).toEqual([true]);
  });
});
