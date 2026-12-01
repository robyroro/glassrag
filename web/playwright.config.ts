import { defineConfig, devices } from "@playwright/test";

const PORT = 8765;
const BASE_URL = `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: BASE_URL,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        // Optional: an installed browser instead of Playwright's download, e.g. "msedge".
        channel: process.env.E2E_BROWSER_CHANNEL,
      },
    },
  ],
  webServer: {
    // Serves the built console (run `npm run build` first) with offline test models.
    command:
      process.env.E2E_SERVER_COMMAND ??
      `uv run --project .. python ../tests/e2e/serve_console.py --port ${PORT}`,
    url: `${BASE_URL}/api/v1/health`,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
