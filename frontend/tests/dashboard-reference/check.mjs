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
  if (pathname === apiProject + "usage/") return send(200, {
    current: { events_ingested: 257, events_delivered: 241, events_failed: 16, event_quota: 50000, events_remaining: 49743 },
    history: [], subscription: project.subscription,
  });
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
  assert.match(sandboxMarkup, /Acme Payments Ltd|Checkout Core/);
  assert.match(sandboxMarkup, /Testing Sandbox Active/);
  assert.doesNotMatch(sandboxMarkup, /Verified QA workspace/);
  assert.equal(mutations.length, 0);
  console.log("Authenticated server rendering, unavailable portal state and deny-by-default studio access passed.");
  if (process.env.HOOKSTRIDE_DASHBOARD_HTTP_ONLY !== "1") {
  browser = await chromium.launch({ executablePath: process.env.HOOKSTRIDE_CHROMIUM_EXECUTABLE || undefined });
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  await context.addCookies([{ name: "hookstride_web_session", value: fixtureSession(secret, ownerToken), url: origin, httpOnly: true }]);
  const page = await context.newPage();
  page.setDefaultTimeout(10_000);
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
  for (const name of ["Inbound Sources", "Destinations", "Routing & Transforms", "DLQ & Recovery", "Delivery Inspector", "Analytics", "Alerts & Issues", "Project settings", "Billing & Quota", "Workspace settings", "Account Settings"]) {
    assert.equal(await nav.getByRole("link", { name, exact: true }).count(), 1, name);
  }
  const theme = page.getByRole("button", { name: "Switch to dark mode" });
  await expect(async () => {
    if (await theme.isVisible()) await theme.click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark", { timeout: 500 });
  }).toPass({ timeout: 10_000 });
  await page.getByRole("button", { name: "Pause", exact: true }).click();
  await page.getByRole("button", { name: "Resume", exact: true }).click();
  for (const width of [1366, 1024, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 768 });
    const actual = await page.evaluate(() => document.documentElement.scrollWidth);
    assert.ok(actual <= width + 1, `Dashboard overflows at ${width}px: ${actual}`);
  }
  const menu = page.getByRole("button", { name: "Toggle workspace navigation" });
  await menu.click();
  await expect(menu).toHaveAttribute("aria-expanded", "true");
  await nav.getByRole("link", { name: "Test Webhook Studio" }).waitFor();
  await nav.getByRole("link", { name: "Test Webhook Studio" }).focus();
  await page.keyboard.press("Escape");
  assert.equal(await page.getByRole("button", { name: "Toggle workspace navigation" }).getAttribute("aria-expanded"), "false");
  await page.setViewportSize({ width: 1366, height: 768 });
  const liveChrome = await sharedChrome();
  await page.getByRole("link", { name: "Send test event" }).click();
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

  await nav.getByRole("link", { name: /Customer Portal/ }).click();
  await page.getByText("Customer portal sessions and subscription controls are not available in this deployment.").waitFor();
  assert.equal(await page.getByRole("button", { name: "Send Customer Test Event" }).isEnabled(), false);
  const sandboxCalls = [];
  await page.getByRole("link", { name: "Open Test Mode", exact: true }).click();
  await page.getByRole("heading", { name: "Delivery Overview & Telemetry" }).waitFor();
  await expect(modeSwitch.getByText("Testing")).toHaveAttribute("aria-current", "page");
  assert.deepEqual(await sharedChrome(), liveChrome);
  page.on("request", request => {
    if (new URL(request.url()).pathname.startsWith("/api/")) sandboxCalls.push(request.url());
  });
  await page.getByRole("button", { name: "Test Webhook Studio", exact: true }).click();
  const projectPicker = page.getByRole("combobox", { name: "Choose project" });
  const dispatch = page.getByRole("button", { name: "Dispatch Signed Test Event", exact: true });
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
  await page.getByText(/No request was sent/).waitFor();
  await page.keyboard.press("Escape");
  assert.deepEqual(sandboxCalls, []);
  assert.equal(mutations.length, 2);
  await page.getByRole("link", { name: "Live dashboard", exact: true }).waitFor();
  await nav.getByRole("button", { name: "Delivery Inspector", exact: false }).click();
  await page.getByRole("heading", { name: "Delivery Inspector", exact: true }).waitFor();
  await nav.getByRole("button", { name: /Customer Portal/ }).click();
  await expect(page.getByRole("button", { name: "Send Customer Test Event" })).toBeDisabled();
  await expect(page.getByText("Customer portal sessions and subscription controls are not available in this deployment.")).toBeVisible();

  await nav.getByRole("button", { name: "Billing & Quota", exact: true }).click();
  await page.getByRole("button", { name: /^Buy .*Flex Credits/ }).click();
  await expect(page.getByText("Flex purchase simulated")).toBeVisible();
  await expect(page.getByText(/Simulated Flex credit purchase/)).toBeVisible();
  assert.deepEqual(sandboxCalls, []);
  assert.equal(mutations.length, 2);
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

  projectInventory = "empty";
  await page.goto(origin + "/dashboard");
  await expect(empty.getByRole("heading")).toHaveText(emptySandboxHeading);
  await expect(page.locator(".hs-shared-metrics")).toHaveCount(0);
  await empty.getByRole("link", { name: "Create First Project" }).click();
  await expect(page.getByRole("heading", { name: "Create a project", exact: true })).toBeVisible();
  projectInventory = "error";
  await page.goto(origin + "/dashboard");
  await expect(page.getByText("Projects could not be loaded.", { exact: false })).toBeVisible();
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
