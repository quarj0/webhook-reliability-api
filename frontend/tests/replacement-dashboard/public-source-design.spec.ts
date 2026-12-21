import { createHmac } from "node:crypto";
import { expect, test } from "@playwright/test";

test("catalog examples lead to the pushed provider detail layout", async ({ page }) => {
  await page.route("**/api/public-source-catalog", route => route.fulfill({ status: 503, json: {} }));
  await page.goto("/integrations");
  const stripe = page.getByRole("row", { name: /Stripe/ });
  await expect(stripe.getByRole("link", { name: /Docs/ })).toHaveAttribute("href", "/integrations/stripe");
  await stripe.getByRole("link", { name: /Docs/ }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Stripe Webhook Integration" })).toBeVisible();
  await expect(page.getByText("Stripe-Signature", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: /Provider credential guidance/ })).toHaveAttribute("href", "/docs#provider-credentials");
});

test("source workbench never verifies a missing or stale digest", async ({ page }) => {
  await page.goto("/tools");
  const secret = "disposable-fixture-only";
  const timestamp = "1766332800";
  const body = "{\"name\":\"O'Reilly\",\"id\":9007199254740993}";
  await page.getByLabel("Signing secret").fill(secret);
  await page.getByLabel("Unix timestamp (seconds)").fill(timestamp);
  await page.getByLabel("Raw JSON body").fill(body);
  await page.getByRole("button", { name: "Compute & compare digest" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("received digest");
  await expect(page.getByText(/MATCH ·/)).toHaveCount(0);
  const digest = createHmac("sha256", secret).update(timestamp + "." + body).digest("hex");
  await page.getByLabel(/Received signature/).fill("v1=" + digest);
  await page.getByRole("button", { name: "Compute & compare digest" }).click();
  await expect(page.getByText(/MATCH · digest matches supplied inputs/)).toBeVisible();
  await page.getByLabel("Raw JSON body").fill(body + " ");
  await expect(page.getByText(/MATCH ·/)).toHaveCount(0);
  await page.getByRole("tab", { name: "Request Builder" }).click();
  const snippet = page.getByRole("main").locator("pre");
  await expect(snippet).toContainText("DESTINATION_UUID");
  await expect(snippet).toContainText("9007199254740993");
  await expect(snippet).toContainText("O'" + String.fromCharCode(92) + "''Reilly");
});

test("published Terms keep the source layout and actual section anchors", async ({ page }) => {
  await page.goto("/terms");
  const terms = page.getByRole("navigation", { name: "Terms sections" });
  await expect(terms.getByRole("link")).toHaveCount(16);
  await terms.getByRole("link", { name: /Plans & billing/ }).click();
  await expect(page).toHaveURL(/#s7$/);
  await expect(page.locator("#s7")).toContainText("Plans, payment and usage measurement");
});
