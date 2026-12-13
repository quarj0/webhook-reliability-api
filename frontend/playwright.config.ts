import { defineConfig, devices } from "@playwright/test";

const requestedPort = process.env.HOOKSTRIDE_E2E_PORT;
const port = requestedPort === "3213" ? 3213 : requestedPort === "3212" ? 3212 : 3211;
const baseURL = `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: true,
  // Avoid overloading Chromium on the shared self-hosted CI runner.
  workers: process.env.CI ? 2 : undefined,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["list"]] : "list",
  use: {
    baseURL,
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
    command: `npm run start -- --hostname 127.0.0.1 -p ${port}`,
    url: baseURL,
    reuseExistingServer: !process.env.CI,
    timeout: 90_000,
    env: {
      HOOKSTRIDE_BACKEND_ORIGIN: "https://example.test",
      HOOKSTRIDE_SESSION_SECRET:
        "staging-browser-tests-only-secret-at-least-32-chars",
    },
  },
});
