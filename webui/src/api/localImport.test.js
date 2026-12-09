import { describe, it, expect, vi, beforeEach } from "vitest";

vi.mock("./client.js", () => ({
  apiRequest: vi.fn(),
}));

import { apiRequest } from "./client.js";
import {
  uploadLocalFiles,
  scanInbox,
  mergeLocalModels,
  updateLocalMetadata,
  uploadLocalModelFile,
  deleteLocalModelFile,
  uploadLocalModelImage,
  setLocalCoverImage,
  deleteLocalModelImage,
} from "./localImport.js";

beforeEach(() => {
  vi.clearAllMocks();
});

describe("localImport api", () => {
  it("uploadLocalFiles posts FormData with files and paths", async () => {
    apiRequest.mockResolvedValue({ success: true, job_id: 1, file_count: 1 });
    const file = new File(["abc"], "benchy.stl", { type: "application/octet-stream" });
    await uploadLocalFiles([file], ["folder/benchy.stl"]);

    expect(apiRequest).toHaveBeenCalledTimes(1);
    const [url, opts] = apiRequest.mock.calls[0];
    expect(url).toBe("/api/local-library/import");
    expect(opts.method).toBe("POST");
    expect(opts.body).toBeInstanceOf(FormData);
    expect(opts.body.getAll("files")).toHaveLength(1);
    expect(opts.body.getAll("paths")).toEqual(["folder/benchy.stl"]);
  });

  it("scanInbox posts to /api/local-library/scan", async () => {
    apiRequest.mockResolvedValue({ success: true, enqueued: [2] });
    const res = await scanInbox();
    expect(res).toEqual({ success: true, enqueued: [2] });
    expect(apiRequest).toHaveBeenCalledWith("/api/local-library/scan", { method: "POST" });
  });

  it("mergeLocalModels posts target_key and source_keys", async () => {
    apiRequest.mockResolvedValue({ id: 10 });
    await mergeLocalModels(10, [11, 12]);
    expect(apiRequest).toHaveBeenCalledWith("/api/local-library/merge", {
      method: "POST",
      body: { target_key: "10", source_keys: ["11", "12"] },
    });
  });

  it("updateLocalMetadata patches metadata", async () => {
    apiRequest.mockResolvedValue({ id: 5, title: "New" });
    await updateLocalMetadata(5, { title: "New", description: "<p>hi</p>" });
    expect(apiRequest).toHaveBeenCalledWith("/api/models/5/local/metadata", {
      method: "PATCH",
      body: { title: "New", description: "<p>hi</p>" },
    });
  });

  it("uploadLocalModelFile posts FormData", async () => {
    apiRequest.mockResolvedValue({ id: 9 });
    const file = new File(["stl"], "part.stl");
    await uploadLocalModelFile(5, file);
    const [url, opts] = apiRequest.mock.calls[0];
    expect(url).toBe("/api/models/5/local/files");
    expect(opts.method).toBe("POST");
    expect(opts.body).toBeInstanceOf(FormData);
    expect(opts.body.get("file")).toBe(file);
  });

  it("deleteLocalModelFile sends DELETE", async () => {
    apiRequest.mockResolvedValue({ success: true });
    await deleteLocalModelFile(5, 9);
    expect(apiRequest).toHaveBeenCalledWith("/api/models/5/local/files/9", {
      method: "DELETE",
    });
  });

  it("uploadLocalModelImage posts FormData", async () => {
    apiRequest.mockResolvedValue({ id: 3, rel_path: "images/a.png" });
    const img = new File(["png"], "a.png", { type: "image/png" });
    await uploadLocalModelImage(5, img);
    const [url, opts] = apiRequest.mock.calls[0];
    expect(url).toBe("/api/models/5/local/images");
    expect(opts.method).toBe("POST");
    expect(opts.body).toBeInstanceOf(FormData);
    expect(opts.body.get("file")).toBe(img);
  });

  it("setLocalCoverImage posts rel_path", async () => {
    apiRequest.mockResolvedValue({ id: 5, cover_rel: "images/a.png" });
    await setLocalCoverImage(5, "images/a.png");
    expect(apiRequest).toHaveBeenCalledWith("/api/models/5/local/images/cover", {
      method: "POST",
      body: { rel_path: "images/a.png" },
    });
  });

  it("deleteLocalModelImage sends DELETE with encoded rel_path", async () => {
    apiRequest.mockResolvedValue({ success: true });
    await deleteLocalModelImage(5, "images/my photo.png");
    expect(apiRequest).toHaveBeenCalledWith(
      "/api/models/5/local/images?rel_path=images%2Fmy%20photo.png",
      { method: "DELETE" },
    );
  });
});
