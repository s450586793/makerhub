import { it, expect } from "vitest";
import { formatDateTime } from "./time.js";

it("按 Asia/Shanghai 展示 UTC 时间", () => {
  expect(formatDateTime("2026-12-09T16:30:05+00:00")).toBe(
    "2026/12/10 00:30:05",
  );
  expect(formatDateTime("")).toBe("");
});
