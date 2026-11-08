import { expect, test } from "@playwright/test";

test("public integration guide accurately presents available providers and limits", async ({ page }) => {
  await page.goto("/integrations");
  await expect(page.getByRole("heading", { name: "Connect the systems you use." })).toBeVisible();

  const providerTable = page.getByRole("table");
  for (const name of ["Stripe", "GitHub", "Paystack", "Custom HMAC"]) {
    await expect(providerTable.getByRole("rowheader", { name })).toBeVisible();
  }
  await expect(providerTable.getByRole("row", { name: /Paystack/ }))
    .toContainText("whsec_");
  await expect(providerTable.getByRole("row", { name: /Paystack/ }))
    .toContainText("Legacy");
  await expect(page.getByText(/when the gateway is enabled/i)).toBeVisible();
  await expect(page.getByText(/verify its webhook in your backend/i)).toBeVisible();
  await expect(page.getByText(/Selecting Custom does not verify/i)).toBeVisible();
  await expect(page.getByRole("heading", { name: /Incoming signature verification/ })).toBeVisible();
  await expect(page.getByText(/not supported/i)).toBeVisible();
  await expect(page.getByText(/Multiple matching rules/)).toBeVisible();
  await expect(page.getByRole("link", { name: /Request an integration/ }))
    .toHaveAttribute("href", "/support");

  for (const width of [375, 768, 1024, 1360]) {
    await page.setViewportSize({ width, height: 840 });
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(overflow, "integrations guide overflow at " + width).toBeLessThanOrEqual(3);
  }
});

test("routing and status have discoverable URLs", async ({ request }) => {
  const home = await request.get("/");
  expect(home.status()).toBe(200);
  const sitemap = await request.get("/sitemap.xml");
  expect(sitemap.status()).toBe(200);
  const xml = await sitemap.text();
  expect(xml).toContain("https://hookstride.com/status");
  expect(xml).toContain("https://hookstride.com/integrations");
});
