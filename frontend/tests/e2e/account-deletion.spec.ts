import { expect, test } from "@playwright/test";

test("deletion email in a different browser fails without login or confirmation", async ({ page }) => {
  await page.goto("/dashboard/account/confirm#token=" + "a".repeat(43));
  await expect(page).toHaveURL(/\/account\/deletion\/confirm$/);
  await expect(page.getByRole("region", { name: "Confirm account deletion" }).getByRole("alert")).toContainText("original signed-in browser");
  await expect(page.getByRole("button", { name: "Permanently delete my account" })).toHaveCount(0);
});

test("missing deletion token cannot submit", async ({ page }) => {
  await page.goto("/account/deletion/confirm");
  await expect(page.getByRole("region", { name: "Confirm account deletion" }).getByRole("alert")).toContainText("valid deletion link");
  await expect(page.getByRole("button", { name: "Permanently delete my account" })).toHaveCount(0);
});
