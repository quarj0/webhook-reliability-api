import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import { pasteCode } from "../helpers/paste-code";

test("complete pasted email code verifies once without Enter, and errors allow retry", async ({
  page,
}) => {
  let attempts = 0;
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/auth/start", (route) =>
    route.fulfill({ json: { challenge: "test-only" } }),
  );
  await page.route("**/api/auth/verify", async (route) => {
    attempts++;
    expect(route.request().postDataJSON().code).toBe("01234567");
    await held;
    await route.fulfill({
      status: 400,
      json: { detail: "Fixture invalid code; try again." },
    });
  });
  await page.goto("/login");
  await page
    .getByRole("textbox", { name: "Email address" })
    .fill("paste@example.test");
  await page.getByRole("button", { name: "Send sign-in code" }).click();
  const input = page.getByRole("textbox", { name: "Verification code" });
  await expect(input).toBeVisible();
  await expect(input).toHaveAttribute("inputmode", "numeric");
  await pasteCode(input, "0123");
  expect(attempts).toBe(0);
  await pasteCode(input, " 0123 4567\n");
  await expect.poll(() => attempts).toBe(1);
  await expect(input).toBeDisabled();
  await pasteCode(input, "01234567");
  await input.evaluate((element) =>
    element
      .closest("form")!
      .dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })),
  );
  expect(attempts).toBe(1);
  release();
  await expect(input).toBeEnabled();
  await pasteCode(input, "01234567");
  await expect.poll(() => attempts).toBe(2);
});

for (const code of ["123 456", " ABCDEF0123456789\n"]) {
  test(
    "complete pasted MFA/recovery code verifies: " +
      code.trim().length +
      " characters",
    async ({ page }) => {
      let attempts = 0;
      await page.route("**/api/auth/mfa/status", (route) =>
        route.fulfill({ json: { pending: true } }),
      );
      await page.route("**/api/auth/mfa/complete", async (route) => {
        attempts++;
        expect(route.request().postDataJSON().code).toBe(
          code.trim().replace(/\s/g, "").toLowerCase(),
        );
        await route.fulfill({
          status: 400,
          json: { detail: "Fixture invalid code." },
        });
      });
      await page.goto("/mfa");
      const input = page.getByRole("textbox", {
        name: "Verification or recovery code",
      });
      await expect(input).toBeVisible();
      await pasteCode(input, "1234");
      expect(attempts).toBe(0);
      await pasteCode(input, code);
      await expect.poll(() => attempts).toBe(1);
    },
  );
}

test("legacy forms verify pasted codes once without Enter", async ({
  page,
}) => {
  const script = await readFile(
    "../apps/controlplane/static/dashboard/pasted-verification.js",
    "utf8",
  );
  await page.route("**/fixture-paste.js", (route) =>
    route.fulfill({ contentType: "text/javascript", body: script }),
  );
  await page.goto("/support");
  await page.setContent(
    '<form id="verify"><input aria-label="Fixture code" data-paste-verification="email" required minlength="8"><button type="submit">Verify</button></form><script type="module" src="/fixture-paste.js"></script>',
  );
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => {
    document.querySelector("form")!.addEventListener("submit", (event) => {
      event.preventDefault();
      document.querySelector("form")!.dataset.attempts = String(
        Number(document.querySelector("form")!.dataset.attempts || 0) + 1,
      );
    });
  });
  const input = page.getByRole("textbox", { name: "Fixture code" });
  await pasteCode(input, " 01234567 ");
  await expect(page.locator("form")).toHaveAttribute("data-attempts", "1");
  await expect(input).toHaveValue("01234567");
  await pasteCode(input, "01234567");
  await input.evaluate((element) => element.closest("form")!.requestSubmit());
  await expect(page.locator("form")).toHaveAttribute("data-attempts", "1");
});
