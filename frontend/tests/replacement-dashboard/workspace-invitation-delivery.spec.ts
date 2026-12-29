import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test } from "@playwright/test";

const site = "https://127.0.0.1:3215";
test.use({ ignoreHTTPSErrors: true });

for (const scenario of ["accepted", "legacy", "foreign", "denied"]) {
  test("ordinary invitation provider receipt: " + scenario, async ({ page, context }) => {
    const secret = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
    const token = "whrctl_fixture_invitation_" + scenario + "_" + randomBytes(8).toString("hex");
    const iv = randomBytes(12);
    const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
    const encrypted = Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt:Date.now()+600000})),cipher.final()]);
    await context.addCookies([{name:"hookstride_web_session",value:Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString("base64url"),url:site,httpOnly:true}]);
    const ssoReads: string[] = [];
    page.on("request", req => { if (new URL(req.url()).pathname.endsWith("/saml")) ssoReads.push(req.url()); });
    await page.goto(site + "/dashboard?mode=production&section=workspace");
    await expect(page.getByRole("row", {name:/owner@example.invalid/})).toBeVisible({timeout:20000});
    await expect(page.getByRole("button", {name:"Open SSO settings"})).toBeVisible();
    expect(ssoReads).toHaveLength(0);
    await page.getByLabel("Invite email address").fill("invitee@example.invalid");
    await page.getByLabel("Invitation role").selectOption("Viewer");
    const createResponsePromise = page.waitForResponse(response =>
      response.request().method() === "POST" && new URL(response.url()).pathname ===
      "/api/control/workspaces/22222222-2222-4222-8222-222222222222/team");
    await page.getByRole("button", {name:"Send Workspace Invite"}).click();
    const create = await createResponsePromise;
    const receipt = await create.json();
    expect(create.status(), JSON.stringify(receipt)).toBe(scenario === "denied" ? 400 : 201);
    if (scenario === "denied") {
      expect(receipt.detail).toContain("Invitation email acceptance could not be confirmed");
    } else if (scenario === "legacy") {
      expect(receipt).toEqual({id:"33333333-3333-4333-8333-333333333333",sent:true});
    } else {
      expect(receipt).toMatchObject({
        id:"33333333-3333-4333-8333-333333333333", sent:true, email_dispatch:"provider_accepted",
        workspace_id: scenario === "foreign" ? "11111111-1111-4111-8111-111111111111" : "22222222-2222-4222-8222-222222222222",
      });
    }
    if(scenario === "accepted"){
      await expect(page.getByText("Invitation accepted for delivery",{exact:true})).toBeVisible();
      await expect(page.getByRole("row", {name:/invitee@example.invalid/})).toBeVisible();
      const resendPromise = page.waitForResponse(response =>
        response.request().method() === "POST" && new URL(response.url()).pathname.endsWith("/33333333-3333-4333-8333-333333333333/resend"));
      await page.getByRole("button",{name:"Resend",exact:true}).click();
      const resend = await resendPromise;
      expect(resend.status()).toBe(201);
      expect(await resend.json()).toMatchObject({id:"44444444-4444-4444-8444-444444444444",
        workspace_id:"22222222-2222-4222-8222-222222222222",email_dispatch:"provider_accepted"});
      await expect(page.getByText("Replacement accepted for delivery",{exact:true})).toBeVisible();
      await expect(page.getByRole("row", {name:/invitee@example.invalid/})).toBeVisible();
    } else {
      await expect(page.getByText("Invitation not confirmed",{exact:true})).toBeVisible();
      await expect(page.getByText("Invitation accepted for delivery",{exact:true})).toHaveCount(0);
    }
    expect(ssoReads).toHaveLength(0);
    await page.getByRole("button",{name:"Open SSO settings"}).click();
    await expect(page.getByText("Enterprise SSO requires plan and security verification",{exact:true})).toBeVisible();
    // React StrictMode may repeat the explicit panel mount in local development.
    // Each request must be scoped to this workspace, and none may precede the click.
    expect(ssoReads.length).toBeGreaterThan(0);
    expect(ssoReads.every(url => new URL(url).pathname === "/api/control/workspaces/22222222-2222-4222-8222-222222222222/saml")).toBe(true);
    await page.getByRole("button",{name:"Close SSO settings"}).click();
    await expect(page.getByText("Enterprise SSO requires plan and security verification",{exact:true})).toHaveCount(0);
  });
}
