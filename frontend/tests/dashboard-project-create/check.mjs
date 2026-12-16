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
const createdProject = { ...project, id: "10400000-0000-4000-8000-000000000055", name: "Fixture Live project", slug: "fixture-live" };
const initialKey = "fixture_not_a_real_api_key";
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
    if (req.method === "POST") {
      let body = "";
      for await (const chunk of req) body += chunk;
      mutations.push(JSON.parse(body));
      await wait(350);
      return send(201, { id: createdProject.id, initial_api_key: initialKey });
    }
    if (projectInventory === "error") return send(503, {});
    return send(200, projectInventory === "empty" ? [] : mutations.length ? [identity, createdProject] : [identity]);
  }
  if (pathname === apiProject) return send(200, identity);
  if (pathname === "/control/v2/projects/" + createdProject.id + "/") return send(200, createdProject);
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

  const dashboard = origin + "/dashboard?view=projects";
  const projectDialog = page.getByRole("dialog", { name: "Create Application Project", exact: true });
  await page.goto(dashboard);
  const add = page.getByRole("link", { name: "Add project", exact: true });
  await add.click();
  await expect(projectDialog).toBeVisible();
  await expect(projectDialog.getByRole("combobox", { name: "Environment Label" })).toBeDisabled();
  await projectDialog.getByRole("textbox", { name: "Project Display Name" }).fill("Cancelled project");
  await projectDialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(projectDialog).toHaveCount(0);
  assert.deepEqual(mutations, []);
  await page.goto(dashboard + "#new-project");
  await expect(projectDialog).toBeVisible();
  await expect(projectDialog.getByRole("textbox", { name: "Project Display Name" })).toHaveValue("");
  await projectDialog.getByRole("textbox", { name: "Project Display Name" }).fill(createdProject.name);
  await projectDialog.locator("form").evaluate(form => { form.requestSubmit(); form.requestSubmit(); });
  const keyDialog = page.getByRole("dialog", { name: "Save your default API key", exact: true });
  await expect(keyDialog).toContainText(initialKey);
  await expect(keyDialog.getByRole("button", { name: "Copy API key", exact: true })).toBeVisible();
  assert.deepEqual(mutations, [{ account_id: project.account_id, name: createdProject.name }]);
  await keyDialog.getByRole("button", { name: "Done", exact: true }).click();
  await expect(page).toHaveURL(origin + "/dashboard/projects/" + createdProject.id + "/settings?tab=keys");
  await expect(page.getByText(initialKey, { exact: true })).toHaveCount(0);

  await page.goto(origin + "/dashboard-test");
  const nav = page.getByRole("navigation", { name: "Workspace navigation" });
  await nav.getByRole("button", { name: "Projects", exact: true }).click();
  const newProject = page.getByRole("button", { name: "New Project", exact: true });
  await newProject.click();
  await projectDialog.getByRole("textbox", { name: "Project Display Name" }).fill("Cancelled test project");
  await projectDialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(projectDialog).toHaveCount(0);
  await newProject.click();
  await expect(projectDialog.getByRole("textbox", { name: "Project Display Name" })).toHaveValue("");
  await projectDialog.getByRole("textbox", { name: "Project Display Name" }).fill("Fixture Test project");
  await projectDialog.getByRole("combobox", { name: "Environment Label" }).selectOption("Development");
  await projectDialog.getByRole("button", { name: "Provision Project" }).click();
  await expect(projectDialog).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Fixture Test project", exact: true })).toBeVisible();
  const testState = await page.evaluate(() => {
    const key = Object.keys(localStorage).find(key => key.startsWith("hookstride.test-mode.v1."));
    return JSON.parse(localStorage.getItem(key)).state;
  });
  assert.equal(testState.projects.find(project => project.id === testState.activeProjectId)?.name, "Fixture Test project");
  assert.equal(mutations.length, 1);

  const viewer = await browser.newContext();
  await viewer.addCookies([{ name: "hookstride_web_session", value: fixtureSession(secret, viewerToken), url: origin, httpOnly: true }]);
  const viewerPage = await viewer.newPage();
  await viewerPage.goto(dashboard + "#new-project");
  await expect(viewerPage.getByRole("dialog", { name: "Create Application Project" })).toHaveCount(0);
  await expect(viewerPage.getByRole("button", { name: /New Project/ })).toBeDisabled();
  console.log("Live and Test project dialogs, cancellation, hash links, one-time key, permissions and single scoped POST passed.");
} finally {
  await browser?.close();
  server.kill();
  fixture.close();
}
