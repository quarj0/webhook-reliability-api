import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/integration",
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: "https://127.0.0.1:3213",
    ignoreHTTPSErrors: true,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: "npm run start -- -p 3212",
      url: "http://localhost:3212",
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      env: {
        HOOKSTRIDE_BACKEND_ORIGIN: "https://127.0.0.1:8766",
        HOOKSTRIDE_PUBLIC_API_ORIGIN: "https://api-dev.example.test",
        HOOKSTRIDE_SESSION_SECRET:
          "test-only-cookie-encryption-secret-longer-than-32-characters",
        NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN: "https://127.0.0.1:8766",
      },
    },
    {
      command: "node scripts/https-loopback-proxy.mjs 3213 3212",
      url: "https://127.0.0.1:3213",
      ignoreHTTPSErrors: true,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
});
