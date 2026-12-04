import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";
import { pasteCode } from "../helpers/paste-code";

async function loadBoxes(page: Page) {
  const script = await readFile(
    "../apps/controlplane/static/dashboard/pasted-verification.js", "utf8",
  );
  await page.route("**/fixture-email-boxes.js", (route) =>
    route.fulfill({ contentType: "text/javascript", body: script }),
  );
  await page.goto("/support");
  const digits = Array.from({ length: 8 }, (_, i) =>
    `<input id="code-digit-${i + 1}" aria-label="Digit ${i + 1} of 8"
       inputmode="numeric" maxlength="${i === 0 ? 8 : 1}" required>`,
  ).join("");
  await page.setContent(`<form id="verify-form">
    <label for="code">Verification code</label>
    <input id="code" name="code" data-paste-verification="email" required>
    <div data-email-code-boxes hidden>${digits}</div>
    <button type="submit">Verify and continue</button>
    </form><script type="module" src="/fixture-email-boxes.js"></script>`);
  await expect(page.getByRole("textbox", { name: "Digit 1 of 8" })).toBeVisible();
  await page.evaluate(() => {
    const form = document.querySelector("form")!;
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      form.dataset.attempts = String(Number(form.dataset.attempts || 0) + 1);
      form.dataset.code = String(new FormData(form).get("code"));
    });
  });
}

test("legacy email boxes advance, allow correction, and verify once on the last digit", async ({ page }) => {
  await loadBoxes(page);
  const digit = (n: number) => page.getByRole("textbox", { name: `Digit ${n} of 8` });
  const form = page.locator("#verify-form");
  await expect(page.getByRole("button", { name: "Verify and continue" })).toBeEnabled();
  await digit(1).focus();
  await page.keyboard.type("01");
  await expect(digit(3)).toBeFocused();
  await page.keyboard.press("Backspace");
  await expect(digit(2)).toBeFocused();
  await expect(digit(2)).toHaveValue("");
  await page.keyboard.type("123456");
  await expect(form).not.toHaveAttribute("data-attempts", "1");
  await page.keyboard.type("7");
  await expect(form).toHaveAttribute("data-code", "01234567");
  await expect(form).toHaveAttribute("data-attempts", "1");
  await form.evaluate((element) => (element as HTMLFormElement).requestSubmit());
  await expect(form).toHaveAttribute("data-attempts", "1");
});

test("legacy email boxes distribute a pasted code and keep its leading zero", async ({ page }) => {
  await loadBoxes(page);
  const form = page.locator("#verify-form");
  await pasteCode(page.getByRole("textbox", { name: "Digit 4 of 8" }), " 0123 4567 ");
  await expect(page.getByRole("textbox", { name: "Digit 1 of 8" })).toHaveValue("0");
  await expect(page.getByRole("textbox", { name: "Digit 8 of 8" })).toHaveValue("7");
  await expect(form).toHaveAttribute("data-code", "01234567");
  await expect(form).toHaveAttribute("data-attempts", "1");
});
