const { defineConfig, devices } = require("@playwright/test");

/**
 * The UI smoke test expects the API/frontend server to be started separately:
 *   uvicorn backend.main:app --host 127.0.0.1 --port 8000
 *
 * Keeping this server external makes the test useful in both local development
 * and CI environments where the FastAPI process is managed by the job runner.
 */
module.exports = defineConfig({
  testDir: "./tests/ui",
  testMatch: "**/*.spec.js",
  timeout: 30_000,
  expect: { timeout: 5_000 },
  fullyParallel: true,
  retries: process.env.CI ? 2 : 0,
  reporter: process.env.CI ? [["line"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL || "http://127.0.0.1:8000",
    ...devices["Desktop Chrome"],
    colorScheme: "dark",
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
});