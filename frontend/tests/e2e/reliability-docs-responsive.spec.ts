import { expect, test } from "@playwright/test";

test("recovery documentation is discoverable and responsive", async ({ page }) => {
  await page.goto("/docs#delivery-recovery");
  const section = page.locator("#delivery-recovery");
  await expect(section.getByRole("heading", { name: "Recover and troubleshoot deliveries" })).toBeVisible();
  await expect(section.getByText("Accepted is not delivered")).toBeVisible();
  await expect(section.getByText("Retry a submission safely")).toBeVisible();
  for (const width of [320, 390, 768, 1024, 1366, 1440]) {
    await page.setViewportSize({ width, height: 768 });
    await expect(section).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 3);
  }
  const replay = section.getByRole("link", { name: /Replay API reference/ });
  await replay.click();
  await expect(page).toHaveURL(/#endpoint-post-api-v2-events-id-replay$/);
  await expect(page.locator("#endpoint-post-api-v2-events-id-replay")).toHaveJSProperty("open", true);
  await page.goto("/docs#delivery-recovery");
  await section.getByRole("link", { name: /Metrics API reference/ }).click();
  await expect(page).toHaveURL(/#endpoint-get-api-v2-delivery-metrics$/);
  await expect(page.locator("#endpoint-get-api-v2-delivery-metrics")).toHaveJSProperty("open", true);
  await page.reload();
  await expect(page.locator("#endpoint-get-api-v2-delivery-metrics")).toHaveJSProperty("open", true);
});


test("credential and routing documentation panels keep visible spacing", async ({ page }) => {
  await page.goto("/docs");
  for (const theme of ["light", "dark"]) {
    await page.locator(".docs-app").evaluate((el, value) => el.setAttribute("data-theme", value), theme);
    for (const width of [320, 768, 1366]) {
      await page.setViewportSize({ width, height: 768 });
      const gaps = await page.evaluate(() => {
        const gap = (first: string, second: string) => {
          const a = document.querySelector(first)!.getBoundingClientRect();
          const b = document.querySelector(second)!.getBoundingClientRect();
          return b.top - a.bottom;
        };
        return [
          gap("#provider-credentials > .error-table-wrap", "#provider-credentials > .error-table-wrap + .info-card"),
          gap("#inbound-routing > .steps", "#inbound-routing > .steps + .info-card"),
          gap("#inbound-routing > .info-card", "#inbound-routing > .info-card + .info-card"),
        ];
      });
      for (const gap of gaps) expect(gap).toBeGreaterThanOrEqual(11);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 3);
    }
  }
  const contract = page.locator("#inbound-routing").getByRole("link", { name: "Delivery contract API →" });
  await contract.click();
  await expect(page.locator("#endpoint-post-control-v2-projects-project-id-destinations-destination-id-delivery")).toHaveJSProperty("open", true);
});
