import { expect, test } from "@playwright/test";

for (const width of [375, 1440]) {
  test(`source comparison layout and filters at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/compare");
    const main = page.getByRole("main");
    await expect(main.getByRole("heading", { level: 1 })).toHaveText("HookStride vs. Svix vs. Hookdeck");
    await expect(main.locator(":scope > section")).toHaveCount(3);
    const table = main.getByRole("table");
    await expect(table.getByRole("row")).toHaveCount(8);
    await expect(table.getByRole("row", { name: /Free monthly allowance/ })).toContainText("Up to 50,000 messages / mo");
    await expect(main.getByRole("button", { name: "All capabilities" })).toHaveAttribute("aria-pressed", "true");
    await main.getByRole("button", { name: "Pricing & quotas" }).click();
    await expect(table.getByRole("row")).toHaveCount(4);
    await expect(table.getByText(/See Pricing for the current Flex and Team catalog/)).toBeVisible();
    await expect(table).not.toContainText("25k/$5");
    await main.getByRole("button", { name: "Routing & DX" }).click();
    await expect(table.getByRole("row")).toHaveCount(5);
    await expect(table.getByText("CLI forwards events to localhost")).toBeVisible();
    await expect(main.getByRole("link", { name: "Hookstride vs Svix" })).toHaveAttribute("href", "/compare/svix");
    await expect(main.getByRole("link", { name: /View current pricing/ })).toHaveAttribute("href", "/pricing");
    await expect(main.getByRole("link", { name: "Hookstride vs Hook0" })).toHaveAttribute("href", "/compare/hook0");
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(3);
  });
}
