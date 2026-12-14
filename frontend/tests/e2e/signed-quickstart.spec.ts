import { expect, test } from "@playwright/test";

test("the public quickstart distinguishes event acceptance from delivery", async ({ page }) => {
  await page.goto("/docs#quickstart");
  const quickstart = page.locator("#quickstart");
  await expect(quickstart.getByRole("heading", { name: "Send your first signed webhook" })).toBeVisible();
  await expect(quickstart.locator("#guide-quickstart-curl")).toContainText("/api/v1/events/");
  await expect(quickstart.locator("#guide-quickstart-curl")).toContainText("Bearer $HOOKSTRIDE_API_KEY");
  await expect(quickstart.getByRole("link", { name: "verify the signature" })).toHaveAttribute("href", "#receive-webhooks");
  await expect(quickstart.getByRole("link", { name: "Delivery Logs" })).toBeVisible();
  await expect(quickstart).toContainText("HTTP 2xx attempt");
});
