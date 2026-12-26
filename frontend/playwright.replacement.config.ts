import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests/replacement-dashboard',
  // The dashboard UI is deliberately restored to its disconnected pre-integration
  // version. Its original interaction suite now runs through the actual guarded
  // application route. Keep archived integrated UI specs in the repo for future
  // use, but they are no longer acceptance of the restored UI. The workflow's
  // independent BFF/auth/transport contract checks remain unchanged.
  testMatch: [
    "restored-dashboard.spec.ts",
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
