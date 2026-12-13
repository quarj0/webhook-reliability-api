import { expect, test } from "@playwright/test";

test("homepage rotates distinct value propositions without layout shifts and supports pausing", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.goto("/");
  const hero = page.locator(".hero-headlines");
  const stack = hero.locator(".hero-headline-stack");
  const active = hero.locator('[data-active="true"]');
  await expect(active).toContainText("for both directions.");
  await expect(page.getByRole("heading", { level: 1, name: "Webhook infrastructure for both directions." })).toBeVisible();
  const firstHeight = await stack.evaluate((element) => element.getBoundingClientRect().height);
  await expect(active).toContainText("Scale on your terms.", { timeout: 10_000 });
  expect(await stack.evaluate((element) => element.getBoundingClientRect().height)).toBe(firstHeight);
  await hero.getByRole("button", { name: "Pause headlines" }).click();
  await expect(hero.getByRole("button", { name: "Resume headlines" })).toBeVisible();
  const pausedText = await active.textContent();
  await page.waitForTimeout(5700);
  await expect(active).toHaveText(pausedText!);
  await hero.getByRole("button", { name: "Resume headlines" }).click();
  await expect(active).toContainText("No surprise overages.", { timeout: 10_000 });
});

test("reduced-motion visitors receive a stable primary heading on mobile", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  const hero = page.locator(".hero-headlines");
  await expect(hero.locator(".hero-headline-slide").first()).toBeVisible();
  await expect(hero.locator(".hero-headline-slide").nth(1)).toBeHidden();
  await expect(hero.getByRole("button", { name: "Pause headlines" })).toBeHidden();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(3);
});
