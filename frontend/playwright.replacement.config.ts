import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests/replacement-dashboard',
  workers: 1,
  timeout: 90_000,
  use: { baseURL: 'http://127.0.0.1:3213', browserName: 'chromium' },
  webServer: [{
    command: 'node tests/replacement-dashboard/authenticated-test-server.mjs',
    url: 'http://127.0.0.1:3213/login',
    reuseExistingServer: false,
    env: { HOOKSTRIDE_SESSION_SECRET: process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789' },
    timeout: 120_000,
  }, {
    command: 'node tests/replacement-dashboard/preview-test-server.mjs',
    url: 'http://127.0.0.1:3214/dashboard',
    reuseExistingServer: false,
    timeout: 120_000,
  }],
});
