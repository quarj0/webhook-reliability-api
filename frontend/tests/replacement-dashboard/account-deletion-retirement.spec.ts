import { expect, test } from "@playwright/test";

test("legacy email-link confirmation page cannot confirm deletion", async ({ page }) => {
  await page.goto("/account/deletion/confirm#token=" + "a".repeat(43));
  await expect(
    page.getByRole("heading", { name: "Email-link deletion is no longer supported" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: /Permanently delete my account/i }),
  ).toHaveCount(0);
});

test("legacy email-link deletion APIs are unavailable", async ({ request }) => {
  const start = await request.post("/api/account/deletion", {
    data: { browser: "a".repeat(64) },
  });
  expect(start.status()).toBe(405);

  const confirm = await request.post("/api/account/deletion/confirm", {
    data: { token: "a".repeat(43) },
  });
  expect(confirm.status()).toBe(404);
});
