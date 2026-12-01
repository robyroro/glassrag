/** The API key typed into the console. Kept for this tab only and never written elsewhere. */

const STORAGE_KEY = "rag-engine.api-key";

export function getApiKey(): string | null {
  try {
    return sessionStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setApiKey(value: string): void {
  const key = value.trim();
  if (key) {
    sessionStorage.setItem(STORAGE_KEY, key);
  } else {
    sessionStorage.removeItem(STORAGE_KEY);
  }
}

export function clearApiKey(): void {
  sessionStorage.removeItem(STORAGE_KEY);
}
