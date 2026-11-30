import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: true,
  // Avoid overloading Chromium on the shared self-hosted CI runner.
  workers: process.env.CI ? 2 : undefined,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["list"]] : "list",
  use: {
    baseURL: "http://127.0.0.1:3211",
    trace: "retain-on-failure",
  },
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] } },
    // Pure function and HTTP contract checks do not depend on viewport or touch.
    {
      name: "mobile-chromium",
      grepInvert: /@device-independent/,
      use: { ...devices["Pixel 7"] },
    },
  ],
  webServer: {
    command: "npm run start -- -p 3211",
    url: "http://127.0.0.1:3211",
    reuseExistingServer: !process.env.CI,
    timeout: 90_000,
    env: {
      HOOKSTRIDE_BACKEND_ORIGIN: "https://example.test",
      HOOKSTRIDE_SESSION_SECRET:
        "staging-browser-tests-only-secret-at-least-32-chars",
    },
  },
});
