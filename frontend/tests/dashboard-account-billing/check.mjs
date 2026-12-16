/* Local browser acceptance. All traffic stays on loopback; the real Next routes
   run against an isolated, in-memory control API fixture. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { createServer } from "node:http";
import { once } from "node:events";
import { setTimeout as wait } from "node:timers/promises";
import { chromium, expect } from "@playwright/test";

const project = {
  id: "10400000-0000-4000-8000-000000000001", account_id: "10400000-0000-4000-8000-000000000002",
  account_name: "Verified QA workspace", name: "Verified QA project", slug: "verified-qa",
  role: "owner", is_active: true, monthly_event_quota: 50000, subscription: { plan_code: "free" },
};
const firstDestination = {
  id: "10400000-0000-4000-8000-000000000003", name: "Verified QA receiver",
  url: "https://qa.example.test/receiver", is_active: true,
  created_at: "2026-11-02T00:00:00Z", updated_at: "2026-11-02T00:00:00Z",
};
const secondDestination = {
  ...firstDestination, id: "10400000-0000-4000-8000-000000000005",
  name: "Paused QA receiver", is_active: false,
};
const event = {
  id: "10400000-0000-4000-8000-000000000004", endpoint: firstDestination.id,
  destination_name: firstDestination.name, event_type: "qa.order.created", status: "delivered",
  origin: "api", attempt_count: 1, created_at: "2026-11-02T00:00:05Z",
  delivered_at: "2026-11-02T00:00:05.400Z", last_error: "", replayed_from: null,
};
const start = "2026-11-01T00:00:00Z";
const end = "2026-11-02T00:00:00Z";
const fields = { total: 1, delivered: 1, pending: 0, failed: 0 };
const buckets = Array.from({ length: 25 }, (_, index) => ({
  start: new Date(Date.parse(start) + index * 3_600_000).toISOString(),
  ...(index === 24 ? fields : { total: 0, delivered: 0, pending: 0, failed: 0 }),
}));
const apiProject = "/control/v2/projects/" + project.id + "/";
const actions = "/control/v2/support/project-actions/";
const mutations = [];
let projectInventory = "sample";
const recoveryWrites = [];
let recoveryApiAvailable = true;
const recoveryFixture = {
  included: true, available: true, default_enabled: true, window_hours: 24, max_replays_per_event: 1,
  destinations: [{ id: firstDestination.id, name: firstDestination.name, active: true, enabled: true, effective: true }],
};
const ownerToken = "whrctl_browser_fixture_owner";
const viewerToken = "whrctl_browser_fixture_viewer";
const approvalId = "10400000-0000-4000-8000-000000000006";
const overview = "/dashboard/projects/" + project.id;
const fixture = createServer(async (req, res) => {
  const send = (status, data) => {
    res.writeHead(status, { "Content-Type": "application/json" });
    res.end(JSON.stringify(data));
  };
  const { pathname } = new URL(req.url, "http://127.0.0.1");
  const viewer = req.headers.authorization === "Bearer " + viewerToken;
  const identity = { ...project, role: viewer ? "viewer" : "owner" };
  if (req.method === "POST" && pathname.startsWith(actions)) {
    if (req.headers.authorization !== "Bearer " + ownerToken) return send(403, {});
    let body = "";
    for await (const chunk of req) body += chunk;
    mutations.push({ pathname, body: JSON.parse(body) });
    return pathname === actions + "preview/"
      ? send(200, { approval_id: approvalId })
      : send(200, { result: { id: event.id } });
  }
  if (pathname === "/control/v2/me/") return send(200, {
    email: "qa@example.test", memberships: [{ account_id: project.account_id, account_name: project.account_name, role: identity.role }],
  });
  if (pathname === "/control/v2/projects/") {
    if (projectInventory === "error") return send(503, {});
    return send(200, projectInventory === "empty" ? [] : [identity]);
  }
  if (pathname === apiProject) return send(200, identity);
  if (pathname === "/control/v2/account/deletion/") return send(200, { email: "qa@example.test", workspaces: [project.account_name] });
  if (pathname === apiProject + "billing/") return send(200, {
    subscription: { plan_code: "free", status: "active", flex_credits: 0 },
    plans: {}, records: [{ reference: "fixture-paid-001", status: "success", plan_code: "flex",
      created_at: "2026-11-02T00:00:00Z", currency: "GHS", amount_minor: 3000 }],
  });
  if (pathname === apiProject + "usage/") return send(200, {
    current: { events_ingested: 257, events_delivered: 241, events_failed: 16, event_quota: 50000, events_remaining: 49743 },
    history: [], subscription: project.subscription,
  });
  if (pathname === apiProject + "recovery-settings/") {
    if (!recoveryApiAvailable) return send(404, {});
    if (req.method === "PATCH") {
      if (viewer) return send(403, {});
      let body = "";
      for await (const chunk of req) body += chunk;
      const data = JSON.parse(body);
      if (data.destination_id !== firstDestination.id || typeof data.enabled !== "boolean") return send(400, {});
      recoveryWrites.push(data);
      recoveryFixture.destinations[0] = { ...recoveryFixture.destinations[0], enabled: data.enabled, effective: data.enabled };
    }
    return send(200, recoveryFixture);
  }
  if (pathname === apiProject + "destinations/") return send(200, {
    count: 2, next: null, previous: null, results: [firstDestination, secondDestination],
  });
  if (pathname === apiProject + "events/") return send(200, { count: 1, next: null, previous: null, results: [event] });
  if (pathname === apiProject + "events/" + event.id + "/") return send(200, { ...event, attempts: [], inbound: null });
  if (pathname === apiProject + "delivery-metrics/") return send(200, {
    window: { days: 1, start, end },
    events: { ...fields, recovered_after_retry: 0, terminal_success_rate: 100 },
    attempts: { total: 1, succeeded: 1, mean_duration_ms: 150 },
    trend: { interval: "hour", buckets },
  });
  return send(404, {});
});

function fixtureSession(secret, token) {
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const payload = Buffer.concat([cipher.update(JSON.stringify({ version: 1, token, expiresAt: Date.now() + 3600000 })), cipher.final()]);
  return Buffer.concat([iv, cipher.getAuthTag(), payload]).toString("base64url");
}

const portReservation = createServer().listen(0, "127.0.0.1");
fixture.listen(0, "127.0.0.1");
await Promise.all([once(fixture, "listening"), once(portReservation, "listening")]);
const appPort = portReservation.address().port;
portReservation.close();
const origin = "http://127.0.0.1:" + appPort;
const secret = randomBytes(32).toString("hex");
const server = spawn(process.execPath, ["node_modules/next/dist/bin/next", "dev", "--hostname", "127.0.0.1", "--port", String(appPort)], {
  env: { ...process.env, NEXT_TELEMETRY_DISABLED: "1",
    HOOKSTRIDE_BACKEND_ORIGIN: "http://127.0.0.1:" + fixture.address().port, HOOKSTRIDE_SESSION_SECRET: secret },
  stdio: ["ignore", "pipe", "pipe"],
});
server.stdout.on("data", (data) => process.stdout.write(data));
server.stderr.on("data", (data) => process.stderr.write(data));
let browser;
try {
  const deadline = Date.now() + 60_000;
  for (;;) {
    if (Date.now() > deadline || server.exitCode !== null) throw new Error("Local Next server did not open.");
    if (await fetch(origin + "/login").then(r => r.ok, () => false)) break;
    await wait(250);
  }

  browser = await chromium.launch({ executablePath: process.env.HOOKSTRIDE_CHROMIUM_EXECUTABLE || undefined });
  const context = await browser.newContext({ viewport: { width: 1366, height: 844 } });
  await context.addCookies([{ name: "hookstride_web_session", value: fixtureSession(secret, ownerToken), url: origin, httpOnly: true }]);
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  const assertProfile = async () => {
    for (const title of ["Personal Profile", "Primary Email Address", "Active Login Sessions", "Danger Zone: Delete Personal Account"]) {
      await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
    }
    await expect(page.getByRole("button", { name: "Revoke Session", exact: true })).toBeDisabled();
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.setViewportSize({ width: 1366, height: 844 });
  };
  await page.goto(origin + "/dashboard/account");
  await assertProfile();
  await expect(page.getByRole("button", { name: "Delete account", exact: true })).toBeEnabled();
  await expect(page.getByRole("button", { name: "Send Verification", exact: true })).toBeDisabled();
  await page.route("**/billing/usd-quote", route => route.fulfill({ json: {
    settlement_currency: "GHS", auto_renew: false, rates_attribution_url: "https://www.exchangerate-api.com",
    offers: [
      { plan_code: "flex", flex_bundles: 1, list_currency: "USD", list_amount_minor: 543, credits_per_purchase: 12345, monthly_event_quota: null },
      { plan_code: "team", flex_bundles: 1, list_currency: "USD", list_amount_minor: 2187, credits_per_purchase: 0, monthly_event_quota: 234567 },
    ],
  } }));
  await page.goto(origin + overview + "/billing");
  await expect(page.getByRole("heading", { name: "Workspace allowance", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Payment history", exact: true }).click();
  await expect(page.getByRole("columnheader", { name: "Description", exact: true })).toBeVisible();
  await expect(page.getByText("fixture-paid-001", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Plans & credits", exact: true }).click();
  const cards = page.getByRole("region", { name: "Compare plans", exact: true });
  await expect(cards.getByRole("heading", { level: 3 })).toHaveCount(3);
  await expect(cards.getByText(/5\.43/)).toBeVisible();
  await expect(cards.getByText("12,345 event credits")).toBeVisible();
  await expect(cards.getByText("234,567 events")).toBeVisible();
  const liveBuilder = page.getByRole("region", { name: "Flex Credit Builder", exact: true });
  await expect(liveBuilder.getByRole("spinbutton", { name: "Custom Credit Amount" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Get Flex quote", exact: true })).toBeEnabled();
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  await page.setViewportSize({ width: 1366, height: 844 });

  await page.goto(origin + "/dashboard-test");
  const nav = page.getByRole("navigation", { name: "Workspace navigation" });
  await nav.getByRole("button", { name: /Account Settings/i }).first().click();
  await assertProfile();
  const openAccount = () => nav.getByRole("button", { name: /Account Settings/i }).first().click();
  const state = () => page.evaluate(() => {
    const key = Object.keys(localStorage).find(key => key.startsWith("hookstride.test-mode.v1."));
    return key && JSON.parse(localStorage.getItem(key)).state;
  });
  await page.getByRole("textbox", { name: "Full name", exact: true }).fill("My test account");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await page.getByRole("textbox", { name: "New email address", exact: true }).fill("test-edit@example.test");
  await page.getByRole("button", { name: "Send Verification", exact: true }).click();
  await page.getByRole("textbox", { name: "Test verification code", exact: true }).fill("00000000");
  await page.getByRole("button", { name: "Verify & Switch", exact: true }).click();
  await page.reload();
  await openAccount();
  await expect(page.getByRole("textbox", { name: "Full name", exact: true })).toHaveValue("My test account");
  await expect(page.getByText("test-edit@example.test", { exact: true })).toBeVisible();
  const before = await state();
  await page.getByRole("button", { name: "Delete Account", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Delete Test account", exact: true });
  const submit = dialog.getByRole("button", { name: "Delete Test account", exact: true });
  await expect(submit).toBeDisabled();
  await dialog.getByRole("textbox", { name: "Confirm Test email", exact: true }).fill("demo@example.test");
  await expect(submit).toBeDisabled();
  await dialog.getByRole("textbox", { name: "Confirm Test email", exact: true }).fill("test-edit@example.test");
  await submit.click();
  await expect(page.getByRole("button", { name: "Restore Test account", exact: true })).toBeVisible();
  await page.reload();
  await openAccount();
  await expect(page.getByRole("textbox", { name: "Full name", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Restore Test account", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Full name", exact: true })).toHaveValue("My test account");
  const after = await state();
  assert.deepEqual(after.projects, before.projects);
  assert.deepEqual(after.projectData, before.projectData);
  assert.deepEqual(after.accountProfile, before.accountProfile);
  await nav.getByRole("button", { name: "Billing & Quota", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Workspace allowance", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Plans & credits", exact: true }).click();
  await expect(page.getByRole("region", { name: "Compare plans", exact: true }).getByRole("heading", { level: 3 })).toHaveCount(3);
  await expect(page.getByRole("region", { name: "Flex Credit Builder", exact: true }).getByRole("spinbutton", { name: "Custom Credit Amount" })).toBeEnabled();

  await page.getByRole("button", { name: /^Buy .*Flex Credits/ }).click();
  await page.getByRole("button", { name: "Payment history", exact: true }).click();
  await expect(page.getByRole("columnheader", { name: "Description", exact: true })).toBeVisible();
  await expect(page.getByText(/Simulated Flex credit purchase/)).toBeVisible();
  assert.equal(mutations.length, 0);
  console.log("Live and Test account panel, availability, mobile overflow and billing history checks passed.");
} finally {
  await browser?.close();
  server.kill();
  fixture.close();
}
