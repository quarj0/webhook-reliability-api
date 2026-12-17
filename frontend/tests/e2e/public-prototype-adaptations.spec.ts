import { expect, test } from "@playwright/test";

test("public delivery demo shows both simulated attempts", async ({ page }) => {
  await page.goto("/");
  const demo = page.getByRole("region", { name: "Interactive delivery demo" });
  await demo.getByRole("button", { name: "Simulate delivery" }).click();
  await expect(demo.getByRole("status")).toContainText("502 Bad Gateway");
  await demo.getByRole("button", { name: "Advance to retry" }).click();
  await expect(demo.getByRole("status")).toContainText("200 OK");
  await demo.getByRole("button", { name: "Open Delivery Inspector" }).click();
  const drawer = page.getByRole("dialog", { name: "Delivery Inspector" });
  await expect(drawer.getByRole("listitem")).toHaveText([/502 Bad Gateway/, /200 OK/]);
  await page.keyboard.press("Escape");
  await expect(drawer).not.toBeVisible();
});

test("source filters preserve 24 providers and distinguish native from forwarding", async ({ page }) => {
  await page.goto("/integrations");
  const directory = page.getByRole("region", { name: "20+ Supported Webhook Sources" });
  await expect(directory.getByRole("listitem")).toHaveCount(24);
  await directory.getByRole("button", { name: "Payments", exact: true }).click();
  await expect(directory.getByRole("status")).toHaveText("6 sources shown");
  await expect(directory.getByRole("link", { name: "Stripe native setup" })).toHaveAttribute("href", "#providers-title");
  await expect(directory.getByRole("link", { name: "Forward PayPal events" })).toHaveAttribute("href", "/docs#quickstart");
});

test("Flex estimates are calculated from the published bundle", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("hookstride:display-currency:v1", "GHS"));
  await page.route("**/api/public-billing-catalog", (route) => route.fulfill({ json: {
    schema_version: 1, currency: "GHS", free: { monthly_event_quota: 50000 },
    team: { amount_minor: 19900, monthly_event_quota: 250000, period_days: 30 },
    flex: { amount_minor: 3000, credits_per_purchase: 25000 },
  } }));
  await page.goto("/#pricing");
  const calc = page.getByRole("region", { name: "Estimate your Flex credits" });
  await expect(calc.getByRole("combobox").locator("option")).toHaveCount(20);
  await calc.getByRole("combobox", { name: "Credit bundles" }).selectOption("3");
  await expect(calc).toContainText("75,000");
  await expect(calc).toContainText("GHS 90.00");
  await expect(calc).toContainText("GHS 1.20");
});
