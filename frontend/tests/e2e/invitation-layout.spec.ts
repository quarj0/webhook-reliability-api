import { expect, test } from "@playwright/test";

test("invalid workspace invitations present a readable next step", async ({
  page,
}) => {
  await page.goto("/app/invitations/accept/?token=invalid");
  await expect(
    page.getByRole("heading", { name: "This link isn’t valid" }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Sign in to Hookstride" }),
  ).toHaveAttribute("href", "/login");
  await expect(
    page.getByRole("button", { name: "Accept invitation" }),
  ).toHaveCount(0);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((theme) => {
      document.documentElement.dataset.theme = theme;
    }, theme);
    for (const width of [320, 390, 768, 1366]) {
      await page.setViewportSize({ width, height: 768 });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        ),
      ).toBeLessThanOrEqual(1);
    }
  }
});
