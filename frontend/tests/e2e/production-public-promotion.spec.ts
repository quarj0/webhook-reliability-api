import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";

test("released source catalog declares 201 Created for outbound v1 events", () => {
  const data=JSON.parse(readFileSync(new URL("../../src/data/api-catalog.json",import.meta.url),"utf8"));
  expect(data.endpoints.find((e:{method:string,path:string})=>e.method==="POST"&&e.path==="/api/v1/events/").status).toBe(201);
});

test("production marketing still uses the released v1 and legacy billing contract", async ({ page }) => {
  await page.route("**/api/public-billing-catalog", route => route.fulfill({status:503,body:"{}"}));
  await page.goto("/");
  await expect(page.locator("main")).toContainText("/api/v1/events/");
  await expect(page.locator("main")).not.toContainText("/api/v2/events/");
  await expect(page.getByRole("button",{name:/Accepted.*201 Created/})).toBeVisible();
  const flow=page.getByRole("region",{name:"Illustrative delivery flow"});
  await expect(flow).not.toContainText("202 Accepted");
  await expect(flow.getByRole("button",{name:/Accepted/})).toHaveAttribute("aria-pressed","true");
  const queued=flow.getByRole("button",{name:/Queued/}); await queued.focus(); await queued.press("Enter"); await expect(queued).toHaveAttribute("aria-pressed","true");
  const curl=page.getByRole("button",{name:"cURL",exact:true});const cli=page.getByRole("button",{name:"Hookstride CLI",exact:true});await expect(curl).toHaveAttribute("aria-pressed","true");await cli.focus();await cli.press("Space");await expect(cli).toHaveAttribute("aria-pressed","true");await expect(curl).toHaveAttribute("aria-pressed","false");
  for(const hash of ["getting-started","about","use-cases","features","how-it-works"]) await expect(page.locator("#"+hash)).toHaveCount(1);
  await expect(page.locator("main")).not.toContainText("From $100");
  await page.goto("/pricing");
  await expect(page.getByText("Public catalog unavailable:", {exact:false})).toBeVisible();
  await expect(page.locator("main")).not.toContainText("1 credit per");
  await expect(page.locator("main")).not.toContainText("From $100");
  await page.goto("/docs");
  await expect(page.locator("main")).toContainText("/api/v1/events/");
});
for(const colorScheme of ["light", "dark"] as const) for(const width of [320,1366]) {
  test(`changelog navigation and responsive shell (${colorScheme}, ${width})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await page.setViewportSize({ width, height: 850 });
    await page.goto("/");
    await page.getByRole("link", {name:"Changelog", exact:true}).click();
    await expect(page).toHaveURL(/\/changelog$/);
    await expect(page.getByRole("heading", {name:"What’s new at Hookstride."})).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);
    await expect(page.locator("link[rel=canonical]")).toHaveAttribute("href", "https://hookstride.com/changelog");
  });
}
