import { describe, it, expect, vi, beforeEach } from "vitest";

vi.mock("./client.js", () => ({
  apiRequest: vi.fn(() => Promise.resolve({})),
}));

import { apiRequest } from "./client.js";
import * as lib from "./library.js";

describe("library api", () => {
  beforeEach(() => {
    apiRequest.mockClear();
  });

  it("encodes legacy keys per segment", () => {
    expect(lib.encodeModelKey("local/a b")).toBe("local/a%20b");
    expect(lib.downloadAllUrl(12)).toBe("/api/models/12/download-all");
    expect(lib.downloadAllUrl("local/a b")).toBe(
      "/api/models/local/a%20b/download-all",
    );
  });

  it("listModels drops empty params", async () => {
    await lib.listModels({ q: "龙", tag: "", favorite: null, printed: false, page: 2 });
    expect(apiRequest).toHaveBeenCalledWith(
      "/api/models?q=%E9%BE%99&page=2",
      expect.anything(),
    );
  });

  it("listModels calls bare path when no params remain", async () => {
    await lib.listModels({ q: "", tag: null });
    expect(apiRequest).toHaveBeenCalledWith("/api/models", expect.anything());
  });

  it("getModel and listComments call encoded endpoints", async () => {
    await lib.getModel("local/a b");
    expect(apiRequest).toHaveBeenCalledWith(
      "/api/models/local/a%20b",
      expect.anything(),
    );

    await lib.listComments(12, 20, 10);
    expect(apiRequest).toHaveBeenCalledWith(
      "/api/models/12/comments?offset=20&limit=10",
      expect.anything(),
    );
  });

  it("setFlag posts v0-compatible body", async () => {
    await lib.setFlag(7, "favorite", true);
    expect(apiRequest).toHaveBeenCalledWith("/api/models/flags/favorite", {
      method: "POST",
      body: { model_dir: "7", value: true },
    });
  });

  it("softDelete posts model_dirs as strings", async () => {
    await lib.softDelete([1, "local/a b"]);
    expect(apiRequest).toHaveBeenCalledWith("/api/models/delete", {
      method: "POST",
      body: { model_dirs: ["1", "local/a b"] },
    });
  });

  it("listTags and listAuthors pass q and limit", async () => {
    await lib.listTags("pl", 10);
    expect(apiRequest).toHaveBeenCalledWith(
      "/api/models/tags?q=pl&limit=10",
      expect.anything(),
    );

    await lib.listAuthors("ann");
    expect(apiRequest).toHaveBeenCalledWith(
      "/api/models/authors?q=ann&limit=20",
      expect.anything(),
    );
  });

  it("uploadAttachment posts FormData and deleteAttachment sends DELETE", async () => {
    const file = new File(["hello"], "notes.txt", { type: "text/plain" });
    await lib.uploadAttachment("local/a b", file, {
      name: "readme",
      category: "doc",
    });
    const [path, opts] = apiRequest.mock.calls[0];
    expect(path).toBe("/api/models/local/a%20b/attachments");
    expect(opts.method).toBe("POST");
    expect(opts.body).toBeInstanceOf(FormData);
    expect(opts.body.get("file")).toBe(file);
    expect(opts.body.get("name")).toBe("readme");
    expect(opts.body.get("category")).toBe("doc");

    await lib.deleteAttachment(5, 99);
    expect(apiRequest).toHaveBeenCalledWith("/api/models/5/attachments/99", {
      method: "DELETE",
    });
  });

  it("createBambuLink posts file_id", async () => {
    await lib.createBambuLink(8, 42);
    expect(apiRequest).toHaveBeenCalledWith("/api/models/8/bambu-studio-link", {
      method: "POST",
      body: { file_id: 42 },
    });
  });

  it("filtersToParams maps status", () => {
    expect(
      lib.filtersToParams({ q: "", status: "deleted", sort: "likes" }),
    ).toEqual({ deleted: "only", sort: "likes" });
    expect(lib.filtersToParams({ status: "missing_3mf" })).toEqual({
      missing_3mf: true,
    });
    expect(lib.filtersToParams({ status: "favorite" })).toEqual({
      favorite: true,
    });
    expect(lib.filtersToParams({ status: "printed" })).toEqual({
      printed: true,
    });
    expect(lib.filtersToParams({ status: "source_deleted" })).toEqual({
      source_deleted: true,
    });
  });
});
