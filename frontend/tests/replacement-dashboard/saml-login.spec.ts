import { test, expect } from "@playwright/test";

test("enterprise login preserves passwordless sign-in and starts only an exact company domain without exposing email", async ({ page, request }) => {
  const invalid = await request.get("/api/auth/saml/start?workspace=not-a-workspace");
  expect(invalid.status()).toBe(400);
  expect((await request.get("/api/control/workspaces/11111111-1111-1111-1111-111111111111/saml")).status()).toBe(401);
  await page.goto("/login");
  await expect(page.getByRole("button", { name: "Send sign-in code" })).toBeVisible();
  await page.getByRole("link", { name: "Continue with SAML SSO" }).click();
  await expect(page.getByRole("heading", { name: "Enterprise SSO" })).toBeVisible();
  expect((await request.get("/api/auth/saml/start?domain=employee%40example.com")).status()).toBe(400);
  expect((await request.get("/api/control/workspaces/11111111-1111-1111-1111-111111111111/saml/domain")).status()).toBe(401);
  let started = "";
  await page.route("**/api/auth/saml/start?*", route => {
    started = new URL(route.request().url()).search;
    return route.fulfill({ body: "Redirect fixture", contentType: "text/plain" });
  });
  await page.getByLabel("Work email").fill("employee@EXAMPLE.com");
  await page.getByRole("button", { name: "Continue with SSO" }).click();
  await expect(page.getByText("Redirect fixture")).toBeVisible();
  expect(started).toBe("?domain=example.com");
  await page.goto("/login/saml?unavailable=1");
  await expect(page.getByRole("alert").filter({ hasText: "Enterprise SSO is unavailable for this domain" })).toBeVisible();
});

test("SAML handoff removes the fragment and submits only challenge and MFA code", async ({ page }) => {
  const challenge = "z".repeat(43);
  let sent: unknown = null;
  await page.route("**/api/auth/saml/complete", route => {
    sent = route.request().postDataJSON();
    return route.fulfill({ status: 400, json: { detail: "Test denial" } });
  });
  await page.goto("/login/saml/complete#challenge=" + challenge);
  await expect(page.getByLabel("Authenticator or recovery code")).toBeVisible();
  expect(new URL(page.url()).hash).toBe("");
  const recoveryHelp = page.getByRole("link", { name: "Get account recovery help" });
  await expect(recoveryHelp).toHaveAttribute("href", "/support?topic=account#send-message");
  await expect(page.getByText("Support requires independent identity review.", { exact: false })).toBeVisible();
  expect(sent).toBeNull();
  await page.getByLabel("Authenticator or recovery code").fill("123456");
  await page.getByRole("button", { name: "Verify and continue" }).click();
  await expect(page.getByText("Test denial", { exact: true })).toBeVisible();
  expect(sent).toEqual({ challenge, code: "123456" });
  await page.reload();
  await expect(page.getByText("SSO verification has expired.")).toBeVisible();
});

test("SSO BFF rejects cross-origin MFA completion", async ({ request }) => {
  const response = await request.post("/api/auth/saml/complete", {
    headers: { Origin: "https://untrusted.invalid" }, data: { challenge: "z".repeat(43), code: "123456" },
  });
  expect(response.status()).toBe(403);
});

test("only live workspace owner sees SAML settings and binds an exact persistent subject", async ({ page, context, baseURL }) => {
  const { randomBytes, createCipheriv, createHash } = await import("node:crypto");
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET ?? "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const payload = JSON.stringify({ version: 1, token: "whrctl_fixture_not_real", expiresAt: Date.now()+600000 });
  const encrypted = Buffer.concat([cipher.update(payload), cipher.final()]);
  const session = Buffer.concat([iv, cipher.getAuthTag(), encrypted]).toString("base64url");
  await context.addCookies([{ name: "hookstride_web_session", value: session, url: baseURL!, httpOnly: true }]);
  const workspace = "22222222-2222-2222-2222-222222222222";
  const member = "33333333-3333-4333-8333-333333333333";
  let role = "owner", reads = 0, bound = false;
  let revokePending = false;
  let releaseRevoke: () => void = () => {};
  let writes: unknown[] = [];
  await page.route("**/api/dashboard/live", route => route.fulfill({ json: {
    user: { id: 12, email: "owner@example.invalid" },
    memberships: [{ account_id: workspace, account_name: "Fixture Workspace", role }],
    projects: [], capabilities: {},
  }}));
  await page.route("**/api/control/workspaces/" + workspace + "/team", route => route.fulfill({ json: {
    id: workspace, role, canInvite: true,
    members: [{ id: member, email: "owner@example.invalid", role: "owner" }], invitations: [],
  }}));
  await page.route("**/api/control/workspaces/" + workspace + "/saml", route => {
    reads++;
    return route.fulfill({ json: {
      workspace_id: workspace, status: "configured", runtime_available: true,
      idp_entity_id: "urn:fixture:dev", idp_sso_url: "https://idp.example.invalid/sso",
      certificate_sha256: "a".repeat(64), certificate_expires_at: "2027-01-01T00:00:00Z",
      sp_metadata_url: "https://api.example.invalid/metadata", sp_acs_url: "https://api.example.invalid/acs",
      sign_in_url: "https://api.example.invalid/start",
    }});
  });
  let proofStatus = "unconfigured";
  await page.route("**/api/control/workspaces/" + workspace + "/saml/domain", async route => {
    if (route.request().method() === "PUT") {
      expect(route.request().postDataJSON()).toEqual({ domain: "example.com" }); proofStatus = proofStatus === "verified" ? "renewing" : "pending";
    }
    if (route.request().method() === "POST") proofStatus = "verified";
    if (route.request().method() === "DELETE") proofStatus = "unconfigured";
    return route.fulfill({ json: { status: proofStatus, domain: proofStatus === "unconfigured" ? "" : "example.com",
      txt_name: ["pending", "renewing"].includes(proofStatus) ? "_hookstride-sso.example.com" : "",
      txt_value: ["pending", "renewing"].includes(proofStatus) ? "hookstride-sso=fixture" : "",
      proof_expires_at: "2026-12-22", verified_until: "2027-01-01" } });
  });
  await page.route("**/api/control/workspaces/" + workspace + "/saml/members/" + member, async route => {
    if (route.request().method() === "PUT") {
      writes = [...writes, route.request().postDataJSON()]; bound = true;
    } else if (route.request().method() === "DELETE") {
      revokePending = true;
      await new Promise<void>(resolve => { releaseRevoke = resolve; });
      bound = false;
      return route.fulfill({ json: { success: true }});
    }
    return route.fulfill({ json: { membership_id: member, bound }});
  });
  await page.goto("/dashboard");
  const openTeam = () => page.locator("nav").getByRole("button", { name: /^Workspace & Team/ }).click();
  await openTeam();
  await expect(page.getByRole("heading", { name: "Enterprise SAML SSO" })).toBeVisible();
  expect(reads).toBe(0);
  await page.getByRole("button", { name: "Open SSO settings" }).click();
  await page.getByLabel("Exact company email domain").fill("example.com");
  await page.getByRole("button", { name: "Request DNS proof" }).click();
  await expect(page.getByText("hookstride-sso=fixture", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Verify DNS record" }).click();
  await expect(page.getByText("Domain status: verified")).toBeVisible();
  await page.getByRole("button", { name: "Request DNS proof" }).click();
  await expect(page.getByText("Domain status: renewing")).toBeVisible();
  await expect(page.getByText("Verified until:", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Verify DNS record" }).click();
  await expect(page.getByText("Domain status: verified")).toBeVisible();
  await page.getByRole("button", { name: "Remove domain discovery" }).click();
  await expect(page.getByText("Domain status: unconfigured")).toBeVisible();
  await page.getByLabel("Existing member").selectOption(member);
  await expect(page.getByText("Not bound", { exact: true })).toBeVisible();
  await page.getByLabel("Persistent NameID", { exact: false }).fill("stable-idp-subject");
  await page.getByRole("button", { name: "Bind member" }).click();
  await expect(page.getByText("Bound", { exact: true })).toBeVisible();
  expect(writes).toEqual([{ subject: "stable-idp-subject" }]);
  await page.getByRole("button", { name: "Revoke SSO access" }).click();
  await expect.poll(() => revokePending).toBe(true);
  await expect(page.getByLabel("Existing member")).toBeDisabled();
  releaseRevoke();
  await expect(page.getByText("Not bound", { exact: true })).toBeVisible();
  role = "admin";
  const before = reads;
  await page.reload();
  await openTeam();
  await expect(page.getByRole("row", { name: /owner@example.invalid/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Enterprise SAML SSO" })).toHaveCount(0);
  expect(reads).toBe(before);
});
