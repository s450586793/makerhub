import { it, expect } from "vitest";
import { normalizeThemePreference, resolveTheme, applyTheme } from "./theme.js";

it("规范化与解析主题", () => {
  expect(normalizeThemePreference("neon")).toBe("auto");
  expect(resolveTheme("dark")).toBe("dark");
  expect(resolveTheme("light")).toBe("light");
});

it("applyTheme 写 dataset 与 localStorage", () => {
  expect(applyTheme("dark")).toEqual({ preference: "dark", resolved: "dark" });
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(document.documentElement.dataset.themePreference).toBe("dark");
  expect(localStorage.getItem("makerhub.theme_preference")).toBe("dark");
});
