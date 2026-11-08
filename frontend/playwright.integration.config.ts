import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/integration",
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: "http://localhost:3212",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: "npm run start -- -p 3212",
    url: "http://localhost:3212",
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
    env: {
      HOOKSTRIDE_BACKEND_ORIGIN: "http://127.0.0.1:8765",
      HOOKSTRIDE_SESSION_SECRET: "test-only-cookie-encryption-secret-longer-than-32-characters",
      NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN: "http://127.0.0.1:8765",
    },
  },
});
