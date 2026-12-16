/* Local browser acceptance. All traffic stays on loopback; the real Next routes
   run against an isolated, in-memory control API fixture. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { createServer } from "node:http";
import { once } from "node:events";
import { setTimeout as wait } from "node:timers/promises";
import { chromium, expect } from "@playwright/test";
import { verifySandboxActions } from "./sandbox-actions.mjs";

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
const replayedFixtureId = "10400000-0000-4000-8000-000000000007";
const replayWrites = [];
const mutations = [];
const keyWrites = [];
const createdKeys = [];
const fixtureKeySecret = "whrk_fixture_only_project_key";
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
  if (pathname === apiProject + "api-keys/") {
    if (req.method === "GET") return send(200, createdKeys);
    if (req.method !== "POST" || req.headers.authorization !== "Bearer " + ownerToken) return send(403, {});
    let body = "";
    for await (const chunk of req) body += chunk;
    const data = JSON.parse(body);
    keyWrites.push(data);
    const key = {
      id: "10400000-0000-4000-8000-000000000008", name: data.name,
      masked_key: "whrk_fixture_..._key", is_active: true,
      created_at: new Date().toISOString(), expires_at: new Date(Date.now() + data.expires_days * 86400000).toISOString(),
    };
    createdKeys.push(key);
    return send(201, { api_key: key, key: fixtureKeySecret });
  }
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
  if (pathname === apiProject + "events/" + event.id + "/replay/" && req.method === "POST") {
    if (viewer) return send(403, {});
    replayWrites.push(event.id);
    return send(201, { id: replayedFixtureId });
  }
  if (pathname === apiProject + "events/" + replayedFixtureId + "/") {
    return send(200, { ...event, id: replayedFixtureId, replayed_from: event.id, attempts: [], inbound: null });
  }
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
  const headers = { Cookie: "hookstride_web_session=" + fixtureSession(secret, ownerToken) };
  const rendered = await fetch(origin + overview, { headers });
  assert.equal(rendered.status, 200);
  const markup = await rendered.text();
  for (const label of ["Delivery Throughput", "Verified QA project", "Verified QA receiver", "Configured Destination Endpoints", "Live Event Stream"]) {
    assert.ok(markup.includes(label), label);
  }
  const studioPath = origin + overview + "/test-studio";
  const studio = await fetch(studioPath, { headers });
  assert.equal(studio.status, 200);
  assert.ok((await studio.text()).includes("Delivery Parameters"));
  const viewerRequest = await fetch(studioPath, { headers: {
    Cookie: "hookstride_web_session=" + fixtureSession(secret, viewerToken),
  } });
  assert.equal(viewerRequest.status, 404);
  const portal = await fetch(origin + overview + "/customer-portal", { headers });
  assert.match(await portal.text(), /portal sessions and subscription controls are not available/i);
  const sandbox = await fetch(origin + "/dashboard-test", { headers });
  assert.equal(sandbox.status, 200);
  const sandboxMarkup = await sandbox.text();
  assert.match(sandboxMarkup, /Loading Test Mode/);
  assert.doesNotMatch(sandboxMarkup, /Acme Payments Ltd|Checkout Core/);
  assert.doesNotMatch(sandboxMarkup, new RegExp(ownerToken));
  assert.doesNotMatch(sandboxMarkup, /Verified QA workspace/);
  assert.equal(mutations.length, 0);
  console.log("Authenticated server rendering, unavailable portal state and deny-by-default studio access passed.");
  if (process.env.HOOKSTRIDE_DASHBOARD_HTTP_ONLY !== "1") {
  browser = await chromium.launch({ executablePath: process.env.HOOKSTRIDE_CHROMIUM_EXECUTABLE || undefined });
  await verifySandboxActions({ browser, origin, cookieValue: fixtureSession(secret, "whrctl_browser_fixture_test_actions") });
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  await context.addCookies([{ name: "hookstride_web_session", value: fixtureSession(secret, ownerToken), url: origin, httpOnly: true }]);
  const page = await context.newPage();
  page.setDefaultTimeout(10_000);
  await page.goto(origin + overview);
  await page.goto(origin + overview + "/settings?tab=keys");
  await page.getByRole("button", { name: "+ Generate API key", exact: true }).click();
  const liveKeyDialog = page.getByRole("dialog", { name: "Generate API key" });
  await expect(liveKeyDialog.getByRole("checkbox", { name: /Read events/ })).toBeDisabled();
  await liveKeyDialog.getByLabel("Key name").fill("Fixture integration key");
  await liveKeyDialog.getByLabel("Key lifetime").selectOption("30");
  await liveKeyDialog.getByRole("button", { name: "Generate API key", exact: true }).click();
  const keySecretDialog = page.getByRole("dialog", { name: "Save your API key" });
  await expect(keySecretDialog).toContainText(fixtureKeySecret);
  await keySecretDialog.getByRole("button", { name: "Done", exact: true }).click();
  await expect(page.getByRole("row").filter({ hasText: "Fixture integration key" })).toBeVisible();
  await expect(page.getByText(fixtureKeySecret)).toHaveCount(0);
  assert.deepEqual(keyWrites, [{ name: "Fixture integration key", expires_days: 30 }]);
  await page.goto(origin + overview);
  const nav = page.getByRole("navigation", { name: "Workspace navigation" });
  const modeSwitch = page.getByRole("navigation", { name: "Dashboard mode" });
  const sharedChrome = async () => page.locator(".hs-shared-topbar").evaluate((bar) => ({
    barHeight: bar.getBoundingClientRect().height,
    metricColumns: getComputedStyle(document.querySelector(".hs-shared-metrics")).gridTemplateColumns.split(" ").length,
  }));
  await expect(modeSwitch.getByText("Live dashboard")).toHaveAttribute("aria-current", "page");
  await page.getByRole("heading", { name: project.name }).waitFor();
  await page.getByRole("heading", { name: "Delivery Throughput & Outcomes" }).waitFor();
  await page.getByRole("img", { name: "Delivered, pending and failed events by acceptance time" }).waitFor();
  await page.getByRole("heading", { name: "Configured Destination Endpoints" }).waitFor();
  const usage = page.getByRole("region", { name: "Delivery usage" });
  await expect(usage.locator("dl > div").filter({
    has: page.getByText("Accepted events", { exact: true }),
  }).locator("dd")).toHaveText(/^257\s*Includes API events/);
  assert.equal(await page.getByText("Acme Payments Ltd", { exact: true }).count(), 0);
  assert.equal(await nav.getByRole("link", { name: "Overview" }).getAttribute("aria-current"), "page");
  for (const name of ["Inbound Sources", "Destinations", "Routing & Transforms", "DLQ & Auto-Replay", "Delivery Inspector", "Analytics", "Alerts & Issues", "Project settings", "Billing & Quota", "Workspace settings", "Account Settings"]) {
    assert.equal(await nav.getByRole("link", { name, exact: true }).count(), 1, name);
  }
  const theme = page.getByRole("button", { name: "Switch to dark mode" });
  await expect(async () => {
    if (await theme.isVisible()) await theme.click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark", { timeout: 500 });
  }).toPass({ timeout: 10_000 });
  // Exports send filtered text as native form fields to the fixed project URL.
  // Printing a filter or reading it back into a URL must not reinterpret it.
  const exportPage = await context.newPage();
  const filterText = "invoice & tax + 2026 / id";
  const exportPath = overview.replace("/dashboard/", "/api/") + "/events/export";
  await exportPage.route("**" + exportPath + "?*", route => route.fulfill({
    status: 200, body: "event_id\n", headers: {
      "Content-Type": "text/csv", "Content-Disposition": "attachment; filename=fixture.csv",
    },
  }));
  await exportPage.goto(origin + overview + "/events?q=" + encodeURIComponent(filterText));
  const csv = exportPage.getByRole("button", { name: "Export CSV", exact: true });
  await expect(csv).toBeEnabled();
  const [downloadRequest] = await Promise.all([exportPage.waitForRequest(request => {
    const url = new URL(request.url());
    return url.pathname === exportPath && url.searchParams.has("export_type");
  }), csv.click()]);
  const sentQuery = new URL(downloadRequest.url()).searchParams;
  assert.equal(sentQuery.get("q"), filterText);
  assert.equal(sentQuery.get("export_type"), "csv");
  await exportPage.close();

  await page.getByRole("button", { name: "Pause", exact: true }).click();
  await page.getByRole("button", { name: "Resume", exact: true }).click();
  const defaultOverviewRoute = "**/api/projects/" + project.id + "/overview";
  await page.route(defaultOverviewRoute, route => route.abort());
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByText("Live updates paused. Showing the latest available activity.", { exact: true })).toBeVisible();
  await expect(page.getByRole("img", { name: "Delivered, pending and failed events by acceptance time" })).toBeVisible();
  await page.unroute(defaultOverviewRoute);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByText("Live updates paused. Showing the latest available activity.", { exact: true })).toHaveCount(0);
  for (const width of [1366, 1024, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 768 });
    const actual = await page.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(actual <= width + 1, `Dashboard overflows at ${width}px: ${actual}`);
    const minimumMetricGap = await page.locator(".hs-dashboard .hs-shared-metrics > div").evaluateAll(cards => {
      const bounds = cards.map(card => card.getBoundingClientRect());
      const gaps = [];
      for (let left = 0; left < bounds.length; left++) {
        const a = bounds[left];
        for (const b of bounds.slice(left + 1)) {
          if (Math.min(a.bottom, b.bottom) > Math.max(a.top, b.top)) gaps.push(Math.max(a.left, b.left) - Math.min(a.right, b.right));
          else if (Math.min(a.right, b.right) > Math.max(a.left, b.left)) gaps.push(Math.max(a.top, b.top) - Math.min(a.bottom, b.bottom));
        }
      }
      return gaps.length ? Math.min(...gaps) : null;
    });
    assert.ok(minimumMetricGap !== null && minimumMetricGap >= 11.5,
      `Live metric cards need clearance at ${width}px; measured ${minimumMetricGap}px`);

  }
  const menu = page.getByRole("button", { name: "Open navigation menu" });
  await menu.click();
  await expect(menu).toHaveAttribute("aria-expanded", "true");
  await nav.getByRole("link", { name: "Test Webhook Studio" }).waitFor();
  await nav.getByRole("link", { name: "Test Webhook Studio" }).focus();
  await page.keyboard.press("Escape");
  assert.equal(await page.getByRole("button", { name: "Open navigation menu" }).getAttribute("aria-expanded"), "false");
  await page.setViewportSize({ width: 1366, height: 768 });
  const liveChrome = await sharedChrome();
  await page.getByRole("region", { name: "Live Event Stream" }).getByRole("link", { name: new RegExp(event.event_type) }).click();
  const liveInspector = page.getByRole("dialog", { name: "Delivery details" });
  for (const name of ["Request", "Response", "Attempts", "Overview"]) {
    await liveInspector.getByRole("button", { name, exact: true }).click();
    await expect(liveInspector.getByRole("region", { name, exact: true })).toBeVisible();
  }
  await liveInspector.getByRole("button", { name: "Replay Event", exact: true }).click();
  const replayConfirm = page.getByRole("dialog", { name: "Replay delivery?", exact: true });
  await expect(replayConfirm).toBeVisible();
  await replayConfirm.getByRole("button", { name: "Cancel", exact: true }).click();
  assert.deepEqual(replayWrites, [], "Canceling a Live replay never sends it");
  await liveInspector.getByRole("button", { name: "Replay Event", exact: true }).click();
  await replayConfirm.getByRole("button", { name: "Confirm replay", exact: true }).click();
  await expect(replayConfirm).toHaveCount(0);
  await liveInspector.getByRole("button", { name: "Overview", exact: true }).click();
  await expect(liveInspector.getByText(replayedFixtureId, { exact: true })).toBeVisible();
  await expect(page).toHaveURL(origin + overview);
  assert.deepEqual(replayWrites, [event.id], "One confirmation opens the replay in the same drawer");
  await page.keyboard.press("Escape");
  await page.getByRole("link", { name: "Send test event", exact: true }).click();
  await page.getByRole("heading", { name: "Interactive Test Webhook Studio" }).waitFor();
  const chooser = page.getByRole("combobox", { name: "Destination", exact: true });
  await chooser.selectOption(firstDestination.id);
  assert.equal(await chooser.getByRole("option", { name: secondDestination.name }).count(), 0);
  await page.getByRole("button", { name: "Review signed test" }).click();
  assert.equal(mutations.length, 0);
  await page.getByRole("button", { name: "Send signed test" }).click();
  const receipt = page.getByRole("link", { name: "View the delivery result" });
  await receipt.waitFor();
  assert.equal(await receipt.getAttribute("href"), overview + "/events/" + event.id);
  assert.deepEqual(mutations.map(x => x.pathname), [actions + "preview/", actions + "confirm/"]);
  assert.equal(mutations[1].body.project_id, project.id);
  assert.equal(mutations[1].body.payload.destination_id, firstDestination.id);
  assert.equal(mutations[1].body.approval_id, approvalId);

  await nav.getByRole("link", { name: "Destinations", exact: true }).click();
  const liveReplay = page.getByRole("switch", { name: "Automatic replay for " + firstDestination.name });
  await expect(liveReplay).toHaveAttribute("aria-checked", "true");
  await liveReplay.click();
  await expect(liveReplay).toHaveAttribute("aria-checked", "false");
  assert.deepEqual(recoveryWrites, [{ enabled: false, destination_id: firstDestination.id }]);
  recoveryApiAvailable = false;
  await page.reload();
  await page.getByRole("button", { name: "Register Destination", exact: true }).click();
  const registration = page.getByRole("dialog", { name: "Register Outbound Destination", exact: true });
  const missingRecovery = registration.getByRole("group", { name: "Automatic Outage Replay", exact: true });
  await expect(missingRecovery.getByText("Unavailable", { exact: true }).first()).toBeVisible();
  await expect(missingRecovery.getByRole("switch", { name: "Automatic replay", exact: true })).toBeDisabled();
  await expect(missingRecovery.getByRole("combobox", { name: "Auto-Replay trigger" })).toBeDisabled();
  await expect(missingRecovery.getByRole("combobox", { name: "Auto-Replay cap" })).toBeDisabled();
  assert.deepEqual(await missingRecovery.locator('select option[disabled]').allTextContents(),
    ["When endpoint recovers", "Scheduled sweeps · Unavailable", "3 replays · Unavailable", "5 replays · Unavailable", "10 replays · Unavailable"]);
  const unsupportedCreate = await page.request.post(origin + "/api/projects/" + project.id + "/destinations", {
    headers: { Origin: origin },
    data: { name: "Fixture unavailable replay", url: "https://receiver.example.test/noop", auto_replay_enabled: true },
  });
  assert.equal(unsupportedCreate.status(), 400);
  assert.equal((await unsupportedCreate.json()).detail, "Automatic replay settings are unavailable for destination creation.");
  recoveryApiAvailable = true;
  await registration.getByRole("button", { name: "Close", exact: true }).click();

  await nav.getByRole("link", { name: /Customer Portal/ }).click();
  await page.getByText("Customer portal sessions and subscription controls are not available in this deployment.").waitFor();
  assert.equal(await page.getByRole("button", { name: "Send Customer Test Event" }).isEnabled(), false);
  await nav.getByRole("link", { name: "Support & Docs", exact: true }).click();
  await expect(page).toHaveURL(/\/dashboard\/help(?:\?|$)/);
  await expect(nav).toBeVisible();
  const supportWrites = [];
  const watchSupport = request => {
    if (request.method() === "POST" && new URL(request.url()).pathname.startsWith("/api/support/")) supportWrites.push(request.url());
  };
  page.on("request", watchSupport);
  await page.getByRole("button", { name: "Talk to a human", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Contact a person", exact: true })).toBeVisible();
  assert.deepEqual(supportWrites, [], "Opening a human conversation never contacts support");
  await page.getByRole("button", { name: "Close support", exact: true }).click();
  await expect(page.getByRole("button", { name: "Create Support Ticket", exact: true })).toBeVisible();
  page.off("request", watchSupport);

  const liveTeamPath = "/dashboard/workspaces/" + project.account_id + "/settings?tab=team&project=" + project.id;
  await nav.getByRole("link", { name: "Workspace & Team", exact: true }).click();
  await expect(page).toHaveURL(origin + liveTeamPath);
  const beforeTeam = await page.evaluate(() => performance.timeOrigin);
  await modeSwitch.getByRole("link", { name: "Open Test Mode", exact: true }).click();
  const teamTabs = page.getByRole("navigation", { name: "Workspace settings tabs", exact: true });
  await expect(teamTabs.getByRole("button", { name: "Team", exact: true })).toHaveAttribute("aria-pressed", "true");
  await modeSwitch.getByRole("link", { name: "Live dashboard", exact: true }).click();
  await expect(page).toHaveURL(origin + liveTeamPath);
  assert.equal(await page.evaluate(() => performance.timeOrigin), beforeTeam);
  await nav.getByRole("link", { name: "Support & Docs", exact: true }).click();
  await expect(page).toHaveURL(/\/dashboard\/help(?:\?|$)/);

  const sandboxCalls = [];
  const navigationCount = () => page.evaluate(() => performance.timeOrigin);
  const modeSwitchDocument = await navigationCount();
  await page.getByRole("link", { name: "Open Test Mode", exact: true }).click();
  await expect(page.getByRole("heading", { name: "AI Troubleshooting & Support Tickets", exact: true })).toBeVisible();
  await nav.getByRole("button", { name: "Overview", exact: true }).click();
  await page.getByRole("heading", { name: "Delivery Overview & Telemetry" }).waitFor();
  await expect(modeSwitch.getByText("Testing")).toHaveAttribute("aria-current", "page");
  assert.deepEqual(await sharedChrome(), liveChrome);
  assert.equal(await navigationCount(), modeSwitchDocument, "Live → Test uses the same browser document");
  page.on("request", request => {
    if (new URL(request.url()).pathname.startsWith("/api/")) sandboxCalls.push(request.url());
  });
  await page.getByRole("button", { name: "Test Webhook Studio", exact: true }).click();
  const projectPicker = page.getByRole("combobox", { name: "Choose project" });
  const dispatch = page.getByRole("button", { name: "Review signed test", exact: true });
  const testDestination = page.getByRole("combobox", { name: "Target Destination" });
  await projectPicker.selectOption({ label: "Subscription Ledger" });
  await expect(testDestination).toBeDisabled();
  await expect(dispatch).toBeDisabled();
  await expect(page.getByText("Add a destination in Test Mode before dispatching.", { exact: true })).toBeVisible();
  await dispatch.evaluate(button => button.form.requestSubmit());
  await expect(page.getByText("No test destination", { exact: true })).toBeVisible();
  await projectPicker.selectOption({ label: "Checkout Core" });
  await expect(testDestination).toBeEnabled();
  await dispatch.click();
  await page.getByRole("region", { name: "Review simulated signed test" }).getByRole("button", { name: "Send signed test", exact: true }).click();
  await page.getByText(/No request was sent/).waitFor();
  const testInspector = page.getByRole("dialog", { name: "Delivery details" });
  for (const name of ["Request", "Response", "Attempts", "Overview"]) {
    await testInspector.getByRole("button", { name, exact: true }).click();
    await expect(testInspector.getByRole("region", { name, exact: true })).toBeVisible();
  }
  await page.keyboard.press("Escape");
  await page.getByRole("combobox", { name: "Simulated Receiver Response" }).selectOption("503");
  await dispatch.click();
  await page.getByRole("region", { name: "Review simulated signed test" }).getByRole("button", { name: "Send signed test", exact: true }).click();
  await testInspector.getByRole("button", { name: "Overview", exact: true }).click();
  const failedSandboxId = await testInspector.locator("code").filter({ hasText: /^evt_test_/ }).first().textContent();
  await page.keyboard.press("Escape");
  await nav.getByRole("button", { name: "Destinations", exact: true }).click();
  const mockDestination = page.getByRole("region", { name: "Primary Order Fulfillment destination" });
  await mockDestination.getByRole("button", { name: "Simulate recovery", exact: true }).click();
  await expect(page.getByText("Receiver recovery simulated", { exact: true })).toBeVisible();
  await nav.getByRole("button", { name: /^Delivery Inspector/ }).click();
  await page.getByRole("button", { name: "View delivery " + failedSandboxId, exact: true }).click();
  await testInspector.getByRole("button", { name: "Attempts", exact: true }).click();
  await expect(testInspector.getByText("Automatic replay simulated. No request was sent.", { exact: false })).toBeVisible();
  await expect(testInspector.getByRole("button", { name: /Attempt 2.*HTTP 200/ })).toBeVisible();
  await page.keyboard.press("Escape");
  await nav.getByRole("button", { name: "Destinations", exact: true }).click();
  await mockDestination.getByRole("combobox", { name: /Auto-Replay trigger/ }).selectOption("scheduled");
  await mockDestination.getByRole("combobox", { name: /Auto-Replay cap/ }).selectOption("3");
  await mockDestination.getByRole("button", { name: "Open Test Studio", exact: true }).click();
  await page.getByRole("combobox", { name: "Simulated Receiver Response" }).selectOption("503");
  await dispatch.click();
  await page.getByRole("region", { name: "Review simulated signed test" }).getByRole("button", { name: "Send signed test", exact: true }).click();
  await testInspector.getByRole("button", { name: "Overview", exact: true }).click();
  const scheduledId = await testInspector.locator("code").filter({ hasText: /^evt_test_/ }).first().textContent();
  await page.keyboard.press("Escape");
  await nav.getByRole("button", { name: "Destinations", exact: true }).click();
  await mockDestination.getByRole("button", { name: "Simulate recovery", exact: true }).click();
  await mockDestination.getByRole("button", { name: "Run scheduled sweep", exact: true }).click();
  await expect(page.getByText("Scheduled sweep simulated", { exact: true })).toBeVisible();
  await nav.getByRole("button", { name: /^Delivery Inspector/ }).click();
  await page.getByRole("button", { name: "View delivery " + scheduledId, exact: true }).click();
  await testInspector.getByRole("button", { name: "Attempts", exact: true }).click();
  await expect(testInspector.getByRole("button", { name: /Attempt 2.*HTTP 200/ })).toBeVisible();
  await page.keyboard.press("Escape");
  assert.equal(recoveryWrites.length, 1, "Simulated auto-replay never rewrites the Live setting");

  assert.deepEqual(sandboxCalls, []);
  assert.equal(mutations.length, 2);
  await page.getByRole("link", { name: "Live dashboard", exact: true }).waitFor();
  await nav.getByRole("button", { name: "Delivery Inspector", exact: false }).click();
  await page.getByRole("heading", { name: "Delivery Inspector", exact: true }).waitFor();
  await page.getByRole("button", { name: /^View delivery evt_test_/ }).first().focus();
  await page.keyboard.press("Enter");
  await expect(testInspector).toBeVisible();
  await page.keyboard.press("Escape");
  const simulatePage = async (name) => nav.getByRole("button", { name }).click();
  const visitTabs = async (label, tabs) => {
    const sections = page.getByRole("navigation", { name: label, exact: true });
    for (const name of tabs) {
      const tab = sections.getByRole("button", { name, exact: true });
      await tab.click();
      await expect(tab).toHaveAttribute("aria-pressed", "true");
    }
  };
  await simulatePage(/^Project settings$/);
  await visitTabs("Project settings", ["General", "Access", "Usage", "API keys", "Recovery"]);
  await simulatePage(/^Workspace & Team$/);
  await visitTabs("Workspace settings tabs", ["General", "Team"]);
  await simulatePage(/^Account Settings$/);
  await visitTabs("Account settings tabs", ["General", "Security", "Control tokens"]);
  await page.getByRole("textbox", { name: "Token name" }).fill("Local fixture token");
  await page.getByRole("button", { name: "Create token", exact: true }).click();
  await expect(page.getByRole("button", { name: "Revoke Local fixture token" })).toBeVisible();
  await simulatePage(/^Routing & Transforms$/);
  const sourceChooser = page.getByRole("combobox", { name: "Source", exact: true });
  const destinationChooser = page.getByRole("combobox", { name: "Destination", exact: true });
  await sourceChooser.selectOption({ index: 1 });
  await destinationChooser.selectOption({ index: 1 });
  await page.getByRole("textbox", { name: "Event filter", exact: true }).fill("fixture.durable");
  await page.getByRole("button", { name: "Save Test Connection" }).click();
  await expect(page.getByText(/fixture.durable/)).toBeVisible();
  await simulatePage(/^Analytics$/);
  for (const name of ["7 days", "30 days", "1 day"]) {
    const range = page.getByRole("button", { name, exact: true });
    await range.click();
    await expect(range).toHaveAttribute("aria-pressed", "true");
  }
  await simulatePage(/^Delivery Inspector/);
  const inspectorViews = page.getByRole("navigation", { name: "Inspector views" });
  await inspectorViews.getByRole("button", { name: "Attempts", exact: true }).click();
  await expect(page.getByRole("table", { name: "Simulated delivery attempts" })).toBeVisible();
  await page.getByRole("table", { name: "Simulated delivery attempts" }).getByRole("button").first().click();
  await expect(testInspector.getByRole("region", { name: "Request", exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await simulatePage(/^Alerts & Issues/);
  await visitTabs("Alert sections", ["Activity", "Muted issues", "Settings"]);
  await page.getByRole("button", { name: "Simulate test notification", exact: true }).first().click();
  await expect(page.getByRole("navigation", { name: "Alert sections" }).getByRole("button", { name: "Activity" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("list", { name: "Simulated notification activity" })).toBeVisible();
  await nav.getByRole("button", { name: /Customer Portal/ }).click();
  await expect(page.getByRole("button", { name: "Send Customer Test Event" })).toBeDisabled();
  await expect(page.getByText("Customer portal sessions and subscription controls are not available in this deployment.")).toBeVisible();

  await nav.getByRole("button", { name: "Billing & Quota", exact: true }).click();
  await page.getByRole("button", { name: "Plans & credits", exact: true }).click();
  await page.getByRole("button", { name: /^Buy .*Flex Credits/ }).click();
  await expect(page.getByText("Flex purchase simulated")).toBeVisible();
  await page.getByRole("button", { name: "Payment history", exact: true }).click();
  await expect(page.getByText(/Simulated Flex credit purchase/)).toBeVisible();
  assert.deepEqual(sandboxCalls, []);
  assert.equal(mutations.length, 2);
  const demoPages = [
    "Overview", "Delivery Inspector", "DLQ & Auto-Replay", "Test Webhook Studio", "Inbound Sources",
    "Destinations", "Routing & Transforms", "Customer Portal", "Analytics", "Alerts & Issues",
    "Support & Docs", "Projects", "Workspace & Team", "Project settings", "API Keys & Security", "Billing & Quota", "Account Settings",
  ];
  const overflowingPages = [];
  for (const width of [1366, 390]) {
    await page.setViewportSize({ width, height: 844 });
    for (const name of demoPages) {
      if (width < 1024) await page.getByRole("button", { name: "Open navigation menu", exact: true }).click();
      const menuEntry = nav.getByRole("button").filter({ hasText: name }).first();
      await menuEntry.click();
      await expect(page.locator(".hs-console-heading")).toBeVisible();
      const actualWidth = await page.evaluate(() => document.documentElement.scrollWidth);
      if (actualWidth > width + 2) overflowingPages.push({ name, width, actualWidth });
    }
  }
  await page.setViewportSize({ width: 1366, height: 768 });
  assert.deepEqual(overflowingPages, [], "All Test Mode pages fit desktop and mobile");
  assert.deepEqual(sandboxCalls, [], "Visited all Test Mode pages at desktop and mobile without API requests");
  await nav.getByRole("button", { name: "Projects", exact: true }).click();
  for (const [name, slug] of [["Checkout Core", "checkout-core"], ["Subscription Ledger", "subscription-ledger"]]) {
    await page.getByRole("button", { name: "Delete " + name, exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Delete Test Project" });
    const submit = dialog.getByRole("button", { name: "Delete Test Project" });
    await expect(submit).toBeDisabled();
    await dialog.getByRole("textbox", { name: "Project slug" }).fill(slug);
    await submit.click();
  }
  const empty = page.locator("[data-dashboard-no-projects]");
  await expect(empty.getByRole("heading")).toHaveText("Create your first project to start routing webhooks");
  await expect(page.locator(".hs-shared-metrics")).toHaveCount(0);
  await expect(page.getByText("no-project", { exact: true })).toBeVisible();
  await empty.getByRole("button", { name: "Create First Project" }).click();
  await expect(page.getByRole("button", { name: "Provision Project" })).toBeVisible();
  assert.deepEqual(sandboxCalls, [], "No fetches from Test Mode, including mock deletion");
  assert.equal(mutations.length, 2);
  const emptySandboxHeading = await empty.getByRole("heading").textContent();

  await page.getByPlaceholder("e.g. Checkout Core EU").fill("Saved sandbox project");
  await page.getByRole("button", { name: "Provision Project" }).click();
  await expect(projectPicker.locator("option:checked")).toHaveText("Saved sandbox project");
  assert.deepEqual(sandboxCalls, [], "Creating a Test Mode project never uses a live API");
  const backToLiveDocument = await navigationCount();
  await modeSwitch.getByRole("link", { name: "Live dashboard", exact: true }).click();
  await expect(modeSwitch.getByText("Live dashboard")).toHaveAttribute("aria-current", "page");
  assert.equal(await navigationCount(), backToLiveDocument, "Test → Live uses the same browser document");
  await modeSwitch.getByRole("link", { name: "Open Test Mode", exact: true }).click();
  await expect(projectPicker.locator("option:checked")).toHaveText("Saved sandbox project");
  await expect(projectPicker.getByRole("option", { name: "Checkout Core" })).toHaveCount(0);
  await expect(projectPicker.getByRole("option", { name: "Subscription Ledger" })).toHaveCount(0);
  await page.reload();
  await expect(projectPicker.locator("option:checked")).toHaveText("Saved sandbox project");
  await nav.getByRole("button", { name: "Billing & Quota", exact: true }).click();
  await page.getByRole("button", { name: "Payment history", exact: true }).click();
  await expect(page.getByText(/Simulated Flex credit purchase/)).toBeVisible();
  await nav.getByRole("button", { name: "Projects", exact: true }).click();
  await page.getByRole("button", { name: "Delete Saved sandbox project", exact: true }).click();
  const lastProject = page.getByRole("dialog", { name: "Delete Test Project" });
  await lastProject.getByRole("textbox", { name: "Project slug" }).fill("saved-sandbox-project");
  await lastProject.getByRole("button", { name: "Delete Test Project" }).click();
  await expect(empty.getByRole("heading")).toHaveText(emptySandboxHeading);
  await page.reload();
  await expect(empty.getByRole("heading")).toHaveText(emptySandboxHeading);
  await expect(projectPicker).toHaveCount(0);

  // The same browser storage must not leak another signed session's sandbox.
  await context.addCookies([{ name: "hookstride_web_session", value: fixtureSession(secret, viewerToken), url: origin, httpOnly: true }]);
  await page.reload();
  await expect(projectPicker.locator("option:checked")).toHaveText("Checkout Core");
  await context.addCookies([{ name: "hookstride_web_session", value: fixtureSession(secret, ownerToken), url: origin, httpOnly: true }]);
  await page.reload();
  await expect(empty.getByRole("heading")).toHaveText(emptySandboxHeading);
  assert.equal(mutations.length, 2, "Persistent sandbox operations never mutate live resources");

  projectInventory = "empty";
  await page.goto(origin + "/dashboard");
  await expect(empty.getByRole("heading")).toHaveText(emptySandboxHeading);
  await expect(page.locator(".hs-shared-metrics")).toHaveCount(0);
  for (const name of ["Delivery Inspector", "Inbound Sources", "Destinations", "Routing & Transforms", "Test Webhook Studio"]) {
    const entry = nav.getByRole("link", { name, exact: true });
    await entry.click();
    await expect(entry).toHaveAttribute("aria-current", "page");
    await expect(empty.getByRole("heading")).toHaveText(emptySandboxHeading);
  }
  const securityEntry = nav.getByRole("link", { name: "API Keys & Security", exact: true });
  const beforeSecurity = origin + await securityEntry.getAttribute("href");
  await securityEntry.click();
  await expect(page).toHaveURL(beforeSecurity);
  await modeSwitch.getByRole("link", { name: "Open Test Mode", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Scoped API Keys, MFA & Platform Security", exact: true })).toBeVisible();
  await modeSwitch.getByRole("link", { name: "Live dashboard", exact: true }).click();
  await expect(page).toHaveURL(beforeSecurity);
  await empty.getByRole("link", { name: "Create First Project" }).click();
  await expect(page.getByRole("dialog", { name: "Create Application Project", exact: true })).toBeVisible();
  projectInventory = "error";
  await page.goto(origin + "/dashboard");
  await expect(page.getByText("Projects could not be loaded.", { exact: false })).toBeVisible();
  await expect(page.getByText("Projects unavailable", { exact: true })).toBeVisible();
  await expect(nav.getByRole("link", { name: "Account Settings", exact: true })).toBeVisible();
  await expect(empty).toHaveCount(0);
  projectInventory = "sample";
  const viewer = await browser.newContext();
  await viewer.addCookies([{ name: "hookstride_web_session", value: fixtureSession(secret, viewerToken), url: origin }]);
  const denied = await viewer.newPage();
  await denied.goto(origin + overview);
  const viewerNav = denied.getByRole("navigation", { name: "Workspace navigation" });
  await viewerNav.getByRole("link", { name: "Overview" }).waitFor();
  await expect(viewerNav.getByRole("link", { name: "Alerts & Issues", exact: true })).toHaveCount(0);
  const response = await denied.goto(origin + overview + "/test-studio");
  assert.equal(response.status(), 404);
  assert.equal(mutations.length, 2);
  console.log("Dashboard reference acceptance passed: responsive shell, real route wiring, signed test confirmation, and viewer gate.");
  }
} finally {
  await browser?.close();
  server.kill("SIGTERM");
  fixture.close();
}
