import { expect, test } from "vitest";
import { applyTheme, readTheme, saveTheme } from "./theme";

test("defaults to the system theme", () => {
  expect(readTheme()).toBe("system");
});

test("saving light or dark sets data-theme and persists", () => {
  saveTheme("dark");
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(readTheme()).toBe("dark");
  saveTheme("light");
  expect(document.documentElement.dataset.theme).toBe("light");
});

test("saving system removes the attribute and the stored value", () => {
  saveTheme("dark");
  saveTheme("system");
  expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
  expect(localStorage.getItem("rag-engine.theme")).toBeNull();
});

test("an unknown stored value falls back to system", () => {
  localStorage.setItem("rag-engine.theme", "sepia");
  expect(readTheme()).toBe("system");
  applyTheme(readTheme());
  expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
});
