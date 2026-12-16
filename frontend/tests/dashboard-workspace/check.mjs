// Local browser acceptance. All authenticated requests stay on loopback.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { once } from "node:events";
import { createServer } from "node:http";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium, expect } from "@playwright/test";

const accountId = "11100000-0000-4000-8000-000000000001";
const ownerToken = "whrctl_fixture_workspace_owner";
const viewerToken = "whrctl_fixture_workspace_viewer";
const workspacePath = "/dashboard/workspaces/" + accountId + "/settings";
const controlPath = "/control/v2/workspaces/" + accountId + "/";
let workspaceName = "Verified Workspace Fixture";
const members = [
  { id: "11100000-0000-4000-8000-000000000002", email: "owner@example.test", role: "owner" },
  { id: "11100000-0000-4000-8000-000000000003", email: "admin@example.test", role: "admin" },
];
const writes = [];
const invitations = [];
let teamRequests = 0;
let inviteAllowed = true;
const fixture = createServer(async (request, response) => {
  const send = (status, data) => {
    response.writeHead(status, { "Content-Type": "application/json" });
    response.end(JSON.stringify(data));
  };
  const pathname = new URL(request.url, "http://127.0.0.1").pathname;
  const role = request.headers.authorization === "Bearer " + ownerToken ? "owner"
    : request.headers.authorization === "Bearer " + viewerToken ? "viewer" : null;
  if (!role) return send(401, {});
  const account = { id: accountId, name: workspaceName };
  if (pathname === "/control/v2/projects/") return send(200, []);
  if (pathname === "/control/v2/me/") return send(200, {
    email: role + "@example.test", memberships: [{ account_id: accountId, account_name: workspaceName, role }],
  });
  if (pathname === controlPath + "team/") {
    teamRequests++;
    if (role !== "owner") return send(403, {});
    if (request.method === "GET") return send(200, { account, role, can_invite: inviteAllowed, members, invitations });
    if (!inviteAllowed || request.method !== "POST") return send(403, {});
    let body = "";
    for await (const chunk of request) body += chunk;
    const input = JSON.parse(body);
    writes.push({ ...input, action: "invite" });
    const entry = { id: "11100000-0000-4000-8000-000000000004", ...input, expires_at: "2027-01-02T00:00:00Z" };
    invitations.push(entry);
    return send(201, { id: entry.id, expires_at: entry.expires_at, sent: true });
  }
  if (pathname === controlPath && request.method === "GET") return send(200, { ...account, role });
  if (pathname === controlPath && request.method === "PATCH" && role === "owner") {
    let body = "";
    for await (const chunk of request) body += chunk;
    const { name } = JSON.parse(body);
    writes.push({ name, action: "rename" });
    workspaceName = name;
    return send(200, { id: accountId, name, role });
  }
  return send(404, {});
}).listen(0, "127.0.0.1");

const reservation = createServer().listen(0, "127.0.0.1");
await Promise.all([once(fixture, "listening"), once(reservation, "listening")]);
const port = reservation.address().port;
await new Promise(resolve => reservation.close(resolve));
const origin = "http://127.0.0.1:" + port;
const secret = randomBytes(32).toString("hex");
function sessionCookie(token) {
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const payload = Buffer.concat([cipher.update(JSON.stringify({ version: 1, token, expiresAt: Date.now() + 3600000 })), cipher.final()]);
  return Buffer.concat([iv, cipher.getAuthTag(), payload]).toString("base64url");
}
const server = spawn(process.execPath, ["node_modules/next/dist/bin/next", "dev", "--hostname", "127.0.0.1", "--port", String(port)], {
  env: { ...process.env, NEXT_TELEMETRY_DISABLED: "1", HOOKSTRIDE_SESSION_SECRET: secret,
    HOOKSTRIDE_BACKEND_ORIGIN: "http://127.0.0.1:" + fixture.address().port },
  stdio: ["ignore", "ignore", "inherit"],
});
let browser;
try {
  const deadline = Date.now() + 60_000;
  while (!(await fetch(origin + "/login").then(response => response.ok, () => false))) {
    if (Date.now() > deadline || server.exitCode !== null) throw new Error("Local Next fixture did not start.");
    await sleep(250);
  }
  browser = await chromium.launch({ executablePath: process.env.HOOKSTRIDE_CHROMIUM_EXECUTABLE || undefined });
  async function tab(token) {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    await context.addCookies([{ name: "hookstride_web_session", value: sessionCookie(token), url: origin, httpOnly: true }]);
    return context.newPage();
  }

  const live = await tab(ownerToken);
  await live.goto(origin + workspacePath);
  await expect(live.getByRole("heading", { name: "Organization Profile" })).toBeVisible();
  await expect(live.getByRole("heading", { name: "Invite Team Collaborator" })).toBeVisible();
  await expect(live.getByRole("table", { name: "Workspace members" }).getByText("owner@example.test", { exact: true })).toBeVisible();
  await live.getByRole("textbox", { name: "Workspace Name" }).fill("Renamed Fixture Workspace");
  await live.getByRole("button", { name: "Save changes", exact: true }).click();
  await expect(live.getByRole("heading", { name: "Workspace settings" }).locator("..")).toContainText("Renamed Fixture Workspace");
  await live.getByRole("navigation", { name: "Workspace settings tabs" }).getByRole("link", { name: "Team", exact: true }).click();
  await expect(live.getByRole("heading", { name: "Organization Profile" })).toHaveCount(0);
  await live.getByRole("textbox", { name: "Email address", exact: true }).fill("live-invite@example.test");
  await live.getByRole("combobox", { name: "Workspace role", exact: true }).selectOption("developer");
  await live.getByRole("button", { name: "Send Workspace Invite", exact: true }).click();
  await expect(live.getByRole("table", { name: "Pending workspace invitations" })).toContainText("live-invite@example.test");
  assert.deepEqual(writes, [
    { name: "Renamed Fixture Workspace", action: "rename" },
    { email: "live-invite@example.test", role: "developer", action: "invite" },
  ]);

  inviteAllowed = false;
  await live.reload();
  await expect(live.getByRole("button", { name: "Send Workspace Invite", exact: true })).toBeDisabled();
  await expect(live.getByText(/Team invitations are unavailable on this plan/)).toBeVisible();

  const viewer = await tab(viewerToken);
  const authorizedReads = teamRequests;
  await viewer.goto(origin + workspacePath + "?tab=team");
  await expect(viewer.getByRole("button", { name: "Send Workspace Invite", exact: true })).toBeDisabled();
  await expect(viewer.getByText(/Only workspace owners and admins/)).toBeVisible();
  assert.equal(teamRequests, authorizedReads, "Viewer must not fetch the private roster.");

  const mock = await tab(ownerToken);
  const sandboxWrites = [];
  mock.on("request", request => {
    if (!["GET", "HEAD"].includes(request.method()) && new URL(request.url()).pathname.startsWith("/api/")) sandboxWrites.push(request.url());
  });
  await mock.goto(origin + "/dashboard-test");
  const openWorkspace = () => mock.getByRole("navigation", { name: "Workspace navigation" }).getByRole("button", { name: "Workspace & Team", exact: true }).click();
  await openWorkspace();
  await mock.getByRole("textbox", { name: "Workspace Name" }).fill("Renamed Sandbox");
  await mock.getByRole("button", { name: "Save changes", exact: true }).click();
  await mock.getByRole("navigation", { name: "Workspace settings tabs" }).getByRole("button", { name: "Team", exact: true }).click();
  await mock.getByRole("textbox", { name: "Email address", exact: true }).fill("simulated-invite@example.test");
  await mock.getByRole("button", { name: "Send Workspace Invite", exact: true }).click();
  await expect(mock.getByText("Invitation simulated", { exact: true })).toBeVisible();
  const pending = mock.getByRole("row").filter({ hasText: "simulated-invite@example.test" });
  await expect(pending).toBeVisible();
  await pending.getByRole("button", { name: "Resend", exact: true }).click();
  await expect(mock.getByText("Invitation resend simulated", { exact: true })).toBeVisible();
  await mock.reload();
  await openWorkspace();
  await expect(mock.getByRole("textbox", { name: "Workspace Name" })).toHaveValue("Renamed Sandbox");
  await expect(pending).toBeVisible();
  mock.once("dialog", dialog => void dialog.accept());
  await pending.getByRole("button", { name: "Revoke invite", exact: true }).click();
  await expect(pending).toHaveCount(0);
  await mock.setViewportSize({ width: 360, height: 760 });
  assert.equal(await mock.evaluate(() => document.documentElement.scrollWidth - innerWidth), 0, "Workspace tables must not overflow the page.");
  assert.equal(writes.length, 2);
  assert.deepEqual(sandboxWrites, []);
  console.log("Workspace & Team: shared tabs, Live owner mutations, invite plan/viewer gates, and isolated persisted sandbox verified.");
} finally {
  await browser?.close();
  server.kill("SIGTERM");
  fixture.close();
}
