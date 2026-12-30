import { expect, test } from "@playwright/test";

test("public delivery lifecycle exposes four selectable, bounded stages", async ({ page }) => {
  for (const width of [375, 1366]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/");
    const flow = page.getByRole("region", { name: "Illustrative delivery flow" });
    await expect(flow.getByRole("button")).toHaveCount(4);
    await flow.getByRole("button", { name: /Queued/ }).click();
    await expect(flow.getByRole("heading", { level: 3 })).toBeVisible();
    const queued = await flow.getByRole("heading", { level: 3 }).textContent();
    await flow.getByRole("button", { name: /DLQ/ }).click();
    await expect(flow.getByRole("heading", { level: 3 })).not.toHaveText(queued!);
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(3);
  }
});
