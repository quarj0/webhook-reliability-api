import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import { pasteCode } from "../helpers/paste-code";

test("complete email code verifies once on typing or paste, and errors allow manual retry", async ({
  page,
}) => {
  const attempts: string[] = [];
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/auth/start", (route) =>
    route.fulfill({ json: { challenge: "test-only" } }),
  );
  await page.route("**/api/auth/verify", async (route) => {
    attempts.push(route.request().postDataJSON().code);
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
  const group = page.getByRole("group", { name: "Verification code" });
  const boxes = group.getByRole("textbox");
  const input = boxes.first();
  await expect(boxes).toHaveCount(8);
  await expect(input).toBeVisible();
  await expect(input).toHaveAttribute("inputmode", "numeric");
  await expect(input).toHaveAttribute("autocomplete", "one-time-code");
  for (const width of [320, 390, 1366]) {
    await page.setViewportSize({ width, height: 768 });
    await expect(boxes.last()).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(2);
  }
  await pasteCode(input, "0123");
  expect(attempts.length).toBe(0);
  await pasteCode(boxes.nth(3), " 0123 4567\n");
  await expect.poll(() => attempts.length).toBe(1);
  await expect(input).toBeDisabled();
  await pasteCode(input, "01234567");
  await input.evaluate((element) =>
    element
      .closest("form")!
      .dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })),
  );
  expect(attempts.length).toBe(1);
  release();
  await expect(input).toBeEnabled();
  await pasteCode(input, "01234567");
  await expect(input).toHaveValue("0");
  await expect(boxes.last()).toHaveValue("7");
  expect(attempts).toEqual(["01234567"]);
  await page.getByRole("button", { name: "Verify and continue" }).click();
  await expect.poll(() => attempts).toEqual(["01234567", "01234567"]);

  await expect(input).toBeEnabled();
  for (const box of await boxes.all()) await box.clear();
  await input.focus();
  await page.keyboard.type("0765432");
  await expect(boxes.last()).toBeFocused();
  expect(attempts).toHaveLength(2);
  await page.keyboard.press("ArrowLeft");
  await expect(boxes.nth(6)).toBeFocused();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Backspace");
  await expect(boxes.nth(6)).toBeFocused();
  await expect(boxes.nth(6)).toHaveValue("");
  await page.keyboard.type("21");
  await expect.poll(() => attempts).toEqual(["01234567", "01234567", "07654321"]);
  await expect(input).toBeEnabled();
  await pasteCode(input, "07654321");
  expect(attempts).toHaveLength(3);

  // Pending legacy challenges can still finish without an extra keyboard switch.
  await expect(page.getByRole("button", { name: "My code includes letters" })).toHaveCount(0);
  await expect(input).toHaveAttribute("inputmode", "numeric");
  for (const box of await boxes.all()) await box.clear();
  await input.focus();
  await page.keyboard.type("ACDEF234");
  expect(attempts).toHaveLength(3);
  await page.getByRole("button", { name: "Verify and continue" }).click();
  await expect.poll(() => attempts).toEqual(["01234567", "01234567", "07654321", "ACDEF234"]);
  await expect(input).toBeEnabled();
  // Browser/OS OTP suggestions deliver the full value to the first field.
  await input.fill("01345678");
  await expect.poll(() => attempts).toEqual(["01234567", "01234567", "07654321", "ACDEF234", "01345678"]);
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
