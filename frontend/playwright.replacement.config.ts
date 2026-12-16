import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests/replacement-dashboard',
  workers: 1,
  timeout: 90_000,
  use: { baseURL: 'http://127.0.0.1:3213', browserName: 'chromium' },
  webServer: {
    command: 'pnpm start --hostname 127.0.0.1 --port 3213',
    url: 'http://127.0.0.1:3213/dashboard',
    reuseExistingServer: !process.env.CI,
    env: { HOOKSTRIDE_SESSION_SECRET: process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789' },
    timeout: 120_000,
  },
});
