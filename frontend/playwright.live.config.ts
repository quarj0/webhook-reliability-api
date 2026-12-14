import { defineConfig, devices } from "@playwright/test";

// Read-only checks of deployed development environments. No local test server.
const frontend =
  process.env.HOOKSTRIDE_LIVE_FRONTEND_URL ??
  "https://hookstride-dev.quarjoba.workers.dev";

export default defineConfig({
  testDir: "./tests/live",
  timeout: 45_000,
  expect: { timeout: 12_000 },
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  workers: 2,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: frontend,
    navigationTimeout: 30_000,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "desktop-chromium", use: { ...devices["Desktop Chrome"] } },
    { name: "mobile-chromium", use: { ...devices["Pixel 7"] } },
  ],
});
