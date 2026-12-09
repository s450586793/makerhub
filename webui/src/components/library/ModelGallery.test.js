import { mount } from "@vue/test-utils";
import { describe, it, expect } from "vitest";
import ModelGallery from "./ModelGallery.vue";

describe("ModelGallery", () => {
  it("switches image with arrow keys and handles empty", async () => {
    const w = mount(ModelGallery, {
      props: {
        title: "t",
        images: [
          { id: 1, url: "/archive/a.jpg" },
          { id: 2, url: "/archive/b.jpg" },
        ],
      },
    });
    expect(w.find(".gallery__main img").attributes("src")).toBe("/archive/a.jpg");
    await w.find(".gallery").trigger("keydown", { key: "ArrowRight" });
    expect(w.find(".gallery__main img").attributes("src")).toBe("/archive/b.jpg");
    await w.find(".gallery").trigger("keydown", { key: "ArrowLeft" });
    expect(w.find(".gallery__main img").attributes("src")).toBe("/archive/a.jpg");

    expect(
      mount(ModelGallery, { props: { title: "t", images: [] } })
        .find(".gallery__empty")
        .exists(),
    ).toBe(true);
  });

  it("switches image via buttons and thumbnails", async () => {
    const w = mount(ModelGallery, {
      props: {
        title: "t",
        images: [
          { id: 1, url: "/archive/a.jpg" },
          { id: 2, url: "/archive/b.jpg" },
        ],
      },
    });
    await w.find('[data-test="gallery-next"]').trigger("click");
    expect(w.find(".gallery__main img").attributes("src")).toBe("/archive/b.jpg");
    await w.findAll('[data-test="gallery-thumb"]')[0].trigger("click");
    expect(w.find(".gallery__main img").attributes("src")).toBe("/archive/a.jpg");
  });
});
