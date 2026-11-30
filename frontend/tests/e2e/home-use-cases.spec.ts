import { expect, test } from "@playwright/test";

test("homepage presents eight distinct responsive application use cases", async ({ page }) => {
  await page.goto("/");
  const section = page.locator("#use-cases");
  const cards = section.locator("article.feature");
  await expect(cards).toHaveCount(8);
  await expect(cards.nth(6).getByRole("heading", { name: "Data & synchronization" })).toBeVisible();
  await expect(cards.nth(6).locator("code")).toHaveText("record.updated");
  await expect(cards.nth(7).getByRole("heading", { name: "Education & learning" })).toBeVisible();
  await expect(cards.nth(7).locator("code")).toHaveText("course.completed");
  for (const width of [390, 768, 1366]) {
    await page.setViewportSize({ width, height: 768 });
    await expect.poll(() => section.evaluate(element => element.scrollWidth <= element.clientWidth + 2)).toBe(true);
  }
});
