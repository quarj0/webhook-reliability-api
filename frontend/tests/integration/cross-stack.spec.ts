import { createHmac, randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";

import { expect, test } from "@playwright/test";

function codeFor(secret: string): string {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const bytes: number[] = [];
  let buffer = 0;
  let bits = 0;
  for (const character of secret.replace(/=+$/, "").toUpperCase()) {
    buffer = (buffer << 5) | alphabet.indexOf(character);
    bits += 5;
    if (bits >= 8) {
      bits -= 8;
      bytes.push((buffer >>> bits) & 0xff);
    }
  }
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000)));
  const hash = createHmac("sha1", Buffer.from(bytes)).update(counter).digest();
  const offset = hash[hash.length - 1] & 0x0f;
  const value = (hash.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return value.toString().padStart(6, "0");
}

test("real Next.js and Django login, MFA, project and incoming-webhook integration", async ({ page }) => {
  const email = "integration.owner." + randomUUID() + "@example.test";
  await page.goto("/login");
  await page.getByRole("textbox", { name: "Email address" }).fill(email);
  const start = page.waitForResponse(response => response.url().includes("/api/auth/start"));
  await page.getByRole("button", { name: /Send sign-in code/i }).click();
  const startResponse = await start;
  expect(startResponse.status(), await startResponse.text()).toBe(200);
  await expect(page.getByRole("heading", { name: "Verify your email" })).toBeVisible();

  const path = process.env.HOOKSTRIDE_E2E_CODE_FILE;
  if (!path) throw new Error("HOOKSTRIDE_E2E_CODE_FILE is required in CI");
  let verification = "";
  await expect.poll(async () => {
    try {
      const message = JSON.parse(await readFile(path, "utf8")) as {
        email: string; code: string;
      };
      if (message.email === email) verification = message.code;
    } catch { /* The backend email capture has not written its first code yet. */ }
    return verification.length;
  }, { timeout: 15_000 }).toBe(8);
  await page.getByRole("textbox", { name: "Verification code" }).fill(verification);
  await page.getByRole("button", { name: /Verify and continue/i }).click();
  await expect(page).toHaveURL(/\/mfa/);
  await expect(page.getByRole("heading", { name: "Set up your authenticator" })).toBeVisible();

  const key = page.locator("code");
  await expect(key).toBeVisible();
  const secret = (await key.innerText()).trim();
  await page.getByRole("textbox", { name: "Verification or recovery code" }).fill(codeFor(secret));
  await page.getByRole("button", { name: "Verify and continue" }).click();
  await expect(page.getByRole("heading", { name: "Save your recovery codes" })).toBeVisible();
  await page.getByRole("button", { name: "I have saved these" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: /Make every event count/i })).toBeVisible();

  // Management tokens are labelled and shown once, with a masked, revocable history.
  await page.goto("/dashboard/control-token");
  await expect(page.getByRole("heading", { name: "Previously generated tokens" })).toBeVisible();
  await page.getByRole("textbox", { name: "App or purpose" }).fill("Integration CI");
  await page.getByRole("combobox", { name: "Expiry" }).selectOption("7");
  await page.getByRole("button", { name: "Generate token →" }).click();
  await expect(page.getByRole("heading", { name: "Your new management token" })).toBeVisible();
  const secretValue = await page.locator("#issued-management-token").innerText();
  expect(secretValue).toMatch(/^whrctl_/);
  await page.getByRole("button", { name: /hide secret/i }).click();
  await expect(page.locator("#issued-management-token")).toHaveCount(0);
  await expect(page.getByText("Integration CI")).toBeVisible();
  await expect(page.locator("tbody tr").first()).toContainText(/whrctl_.*\.{3}/);
  await page.reload();
  await expect(page.getByText("Integration CI")).toBeVisible();
  await expect(page.locator("#issued-management-token")).toHaveCount(0);

  // Regression for the 1024px screenshot: the status and Revoke button must
  // remain readable with the sidebar; on phones, each token becomes a card.
  const priorViewport = page.viewportSize();
  for (const width of [320, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    const history = page.locator(".management-token-history");
    const status = history.locator(".management-token-status").first();
    const revokeButton = history.getByRole("button", { name: "Revoke" }).first();
    await expect(status).toBeVisible();
    await expect(status).toHaveCSS("white-space", "nowrap");
    await expect(revokeButton).toBeVisible();
    await expect(revokeButton).toHaveCSS("white-space", "nowrap");
    const layout = await page.evaluate(() => ({
      documentWidth: document.documentElement.scrollWidth,
      viewportWidth: window.innerWidth,
      statusClipped: [...document.querySelectorAll(".management-token-status")]
        .some(node => node.scrollWidth > node.clientWidth + 2),
      actionClipped: [...document.querySelectorAll(".management-token-revoke")]
        .some(node => node.scrollWidth > node.clientWidth + 2),
    }));
    expect(layout.documentWidth, "Control tokens page must fit " + width + "px")
      .toBeLessThanOrEqual(width + 3);
    expect(layout.statusClipped, "Token status cannot break/clip").toBe(false);
    expect(layout.actionClipped, "Revoke button cannot break/clip").toBe(false);
  }
  if (priorViewport) await page.setViewportSize(priorViewport);

  page.once("dialog", dialog => void dialog.accept());
  await page.locator("tbody tr").filter({ hasText: "Integration CI" })
    .getByRole("button", { name: "Revoke" }).click();
  await expect(page.locator("tbody tr").filter({ hasText: "Integration CI" }))
    .toContainText("revoked");
  await page.goto("/dashboard");


  await page.getByRole("textbox", { name: "Project name" }).fill("Staging");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/dashboard\/projects\/[a-f0-9-]{36}$/i);
  await expect(page.getByRole("heading", { name: "Staging" })).toBeVisible();

  // Empty activity must not offer downloads; status tabs must never reload the page.
  await page.getByRole("link", { name: "Activity", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Webhook delivery logs" })).toBeVisible();
  await expect(page.getByText("0 matching events")).toBeVisible();
  await expect(page.getByRole("link", { name: "Export CSV" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Export JSON" })).toHaveCount(0);
  await expect(page.getByText("Nothing to export")).toBeVisible();
  await page.evaluate(() => {
    (window as Window & { __activityPageMarker?: string }).__activityPageMarker = "retained";
    window.scrollTo(0, document.body.scrollHeight);
  });
  await page.getByRole("button", { name: "Failed", exact: true }).click();
  await expect(page).toHaveURL(/status=failed/);
  await expect(page.getByRole("button", { name: "Failed", exact: true }))
    .toHaveAttribute("aria-pressed", "true");
  await expect(page.getByLabel("Status", { exact: true })).toHaveValue("failed");
  await page.getByLabel("Event type (exact)").fill("demo.changed");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page).toHaveURL(/status=failed/);
  await expect(page).toHaveURL(/event_type=demo.changed/);
  await page.getByRole("link", { name: "Clear", exact: true }).click();
  await expect(page.getByRole("button", { name: "All", exact: true }))
    .toHaveAttribute("aria-pressed", "true");
  await page.evaluate(() => {
    (window as Window & { __activityPageMarker?: string }).__activityPageMarker = "retained";
  });
  await page.getByRole("button", { name: "Failed", exact: true }).click();

  expect(await page.evaluate(() =>
    (window as Window & { __activityPageMarker?: string }).__activityPageMarker
  )).toBe("retained");
  // Cache restoration after navigating away must reconcile the URL and table.
  await page.locator(".workspace-heading .workspace-back").first().click();
  await page.goBack();
  await expect(page).toHaveURL(/status=failed/);
  await expect(page.getByRole("button", { name: "Failed", exact: true }))
    .toHaveAttribute("aria-pressed", "true");
  await expect(page.getByLabel("Status", { exact: true })).toHaveValue("failed");
  await expect(page.getByText("0 matching events")).toBeVisible();
  await page.getByRole("button", { name: "All", exact: true }).click();
  await expect(page.getByRole("button", { name: "All", exact: true }))
    .toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("0 matching events")).toBeVisible();
  await page.getByRole("link", { name: "Staging" }).click();

  await page.getByRole("link", { name: "Destinations", exact: true }).click();
  await page.getByRole("textbox", { name: "Destination name" }).fill("CI Receiver");
  await page.getByRole("textbox", { name: "HTTPS webhook URL" }).fill(
    "https://receiver.example.test/webhook",
  );
  await page.getByRole("button", { name: "Add destination" }).click();
  await expect(page.getByText("CI Receiver")).toBeVisible();

  await page.getByRole("link", { name: "Staging" }).click();
  await page.getByRole("link", { name: "Incoming webhooks" }).click();
  const flow = page.getByRole("navigation", { name: "Set up a connection" });
  await expect(flow.getByRole("link")).toHaveCount(4);
  await expect(flow).toContainText("Connect a sender");
  await expect(flow).toContainText("Choose a destination");
  await expect(flow).toContainText("Configure routing");
  await expect(flow).toContainText("Test the webhook");
  await expect(page.getByText(/Hookstride generates a strong signing secret/)).toBeVisible();
  await expect(page.getByLabel(/Provider verification secret/)).toHaveCount(0);
  await page.getByRole("textbox", { name: "Source name" }).fill("CI inbound");
  await page.getByRole("button", { name: "Create incoming source" }).click();
  await expect(page.getByText("CI inbound", { exact: true }).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Confirm a real delivery" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Example: task.updated" })).toBeVisible();
  await expect(page.locator(".incoming-sample pre")).toContainText("X-Webhook-Signature");
  await expect(page.locator(".incoming-sample pre")).not.toContainText("whrr_");
  await page.getByRole("button", { name: "Add event route" }).click();
  await expect(page.getByText("A matching route or binding exists")).toBeVisible();

  await page.getByRole("link", { name: "Staging" }).click();
  await page.getByRole("link", { name: "Billing", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Billing and subscription" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Payment history (this project only)" })).toBeVisible();

  await page.getByRole("link", { name: "Staging" }).click();
  await page.getByRole("link", { name: "Team", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Workspace team" })).toBeVisible();
});

test("cross-origin browser mutations remain forbidden", async ({ request }) => {
  const result = await request.post("/api/auth/start", {
    headers: { Origin: "https://untrusted.example.test" },
    data: { email: "blocked@example.test" },
  });
  expect(result.status()).toBe(403);
  expect(await result.json()).toEqual({ detail: "Invalid origin." });
});
