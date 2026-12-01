import { expect, test } from "vitest";
import { clearApiKey, getApiKey, setApiKey } from "./apiKey";

test("the key lives in sessionStorage only", () => {
  expect(getApiKey()).toBeNull();
  setApiKey("  secret-key  ");
  expect(getApiKey()).toBe("secret-key");
  expect(sessionStorage.getItem("rag-engine.api-key")).toBe("secret-key");
  expect(localStorage.length).toBe(0);
});

test("an empty key clears it", () => {
  setApiKey("secret-key");
  setApiKey("   ");
  expect(getApiKey()).toBeNull();
  setApiKey("secret-key");
  clearApiKey();
  expect(getApiKey()).toBeNull();
});
