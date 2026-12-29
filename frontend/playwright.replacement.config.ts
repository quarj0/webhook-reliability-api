import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests/replacement-dashboard',
  testMatch: [
    "restored-dashboard.spec.ts",
    "production-delivery.spec.ts",
    "recovery-policy.spec.ts",
    "dead-letter-queue.spec.ts",
    "polling-destinations.spec.ts",
    "mtls-destination.spec.ts",
    "cli-device.spec.ts",
    "dashboard-test-studio.spec.ts",
    "testing-studio-draft.spec.ts",
    "dashboard-toast.spec.ts",
    "delivery-stream.spec.ts",
    "delivery-payload-display.spec.ts",
    "dashboard-preflight-latency.spec.ts",
    "workspace-allowance.spec.ts",
    "workspace-invitation-delivery.spec.ts",
    "advanced-analytics.spec.ts",
    "account-deletion-retirement.spec.ts",
    "account-profile.spec.ts",
    "authenticator-capabilities.spec.ts",
    "compare-source-design.spec.ts",
    "invitation-presentation.spec.ts",
    "login-presentation.spec.ts",
    "mfa-presentation.spec.ts",
    "public-docs-redesign.spec.ts",
    "public-pages.spec.ts",
    "public-pricing.spec.ts",
    "public-source-design.spec.ts",
    "public-support.spec.ts",
    "public-system-theme.spec.ts",
    "saml-login.spec.ts",
    "source-design-screenshots.spec.ts",
    "support-handoff.spec.ts",
    "support-url-security.spec.ts",
  ],
  // The remaining SAML tests exercise the unchanged independent login flow.
  grepInvert: /only live workspace owner sees SAML settings and binds an exact persistent subject/,

  workers: 1,
  timeout: 90_000,
  use: {
    baseURL: 'http://127.0.0.1:3213',
    browserName: 'chromium',
    ...(process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE
      ? { launchOptions: { executablePath: process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE } }
      : {}),
  },
  webServer: [{
    command: 'node tests/replacement-dashboard/authenticated-test-server.mjs',
    url: 'http://127.0.0.1:3213/login',
    reuseExistingServer: false,
    env: { HOOKSTRIDE_SESSION_SECRET: process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789' },
    timeout: 120_000,
  }],
});
