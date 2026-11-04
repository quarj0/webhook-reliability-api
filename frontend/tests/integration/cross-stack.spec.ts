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
  test.setTimeout(90_000); // Multi-step signup, MFA, routing, billing and team checks.
  const email = "integration.owner." + randomUUID() + "@example.test";
  await page.goto("/login?signup=1");
  await page.getByRole("textbox", { name: "Email address" }).fill(email);
  await page.getByRole("textbox", { name: "Workspace name" }).fill("Integration Workspace");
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

  await page.getByRole("textbox", { name: "Project name" }).fill("Staging");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/dashboard\/projects\/[a-f0-9-]{36}$/i);
  await expect(page.getByRole("heading", { name: "Staging" })).toBeVisible();

  await page.getByRole("link", { name: "Destinations", exact: true }).click();
  await page.getByRole("textbox", { name: "Destination name" }).fill("CI Receiver");
  await page.getByRole("textbox", { name: "HTTPS webhook URL" }).fill(
    "https://receiver.example.test/webhook",
  );
  const destinationCreated = page.waitForResponse(response =>
    response.url().includes("/api/projects/") &&
    response.url().endsWith("/destinations") &&
    response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Add destination" }).click();
  const destinationResponse = await destinationCreated;
  expect(destinationResponse.status(), await destinationResponse.text()).toBe(201);
  // Verify durable backend persistence rather than a transient dev-server
  // optimistic state during Next.js Fast Refresh.
  await page.reload();
  await expect(page.getByText("CI Receiver")).toBeVisible();

  await page.getByRole("link", { name: "Connections", exact: true }).click();
  await page.getByRole("textbox", { name: "Source name" }).fill("CI inbound");
  await page.getByRole("combobox", { name: "Default destination" })
    .selectOption({ label: "CI Receiver" });
  await page.getByRole("button", { name: "Create incoming source" }).click();
  await expect(page.getByText("CI inbound", { exact: true }).first()).toBeVisible();
  await expect(
    page.getByRole("row").filter({ hasText: "CI inbound" }).filter({ hasText: "CI Receiver" }),
  ).toContainText("*");

  await page.getByRole("link", { name: "Billing", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Billing for Staging" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Payment history" })).toBeVisible();

  await page.getByRole("link", { name: "Team", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Team & permissions" })).toBeVisible();
});

test("cross-origin browser mutations remain forbidden", async ({ request }) => {
  const result = await request.post("/api/auth/start", {
    headers: { Origin: "https://untrusted.example.test" },
    data: { email: "blocked@example.test" },
  });
  expect(result.status()).toBe(403);
  expect(await result.json()).toEqual({ detail: "Invalid origin." });
});
