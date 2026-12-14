import { expect, test } from "@playwright/test";

test("documentation copy uses a compact accessible icon and preserves exact text", async ({ page }) => {
  await page.goto("/docs");
  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: {
      writeText: async (value: string) => { document.body.dataset.copied = value; },
    }});
  });
  const button = page.getByRole("button", { name: "Copy base URL", exact: true });
  await expect(button).toBeVisible();
  await expect(button.locator("svg")).toHaveCount(1);
  await expect(button).toHaveText("");
  const size = await button.boundingBox();
  expect(size!.width).toBeLessThanOrEqual(36);
  await button.focus();
  await page.keyboard.press("Enter");
  const expected = await page.locator("#base-url").textContent();
  await expect.poll(() => page.evaluate(() => document.body.dataset.copied)).toBe(expected!.trim());
  await expect(button).toHaveAccessibleName("Copy base URL");
  await expect(button).toHaveAttribute("data-copy-state", "copied");
  await expect(button.locator("svg")).toHaveCount(1);
});
