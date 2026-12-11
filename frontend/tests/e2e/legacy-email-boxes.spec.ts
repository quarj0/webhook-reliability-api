import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";

async function loadBoxes(page: Page, enhanced = true) {
  const [script, template] = await Promise.all([
    readFile("../apps/controlplane/static/dashboard/pasted-verification.js", "utf8"),
    readFile("../apps/controlplane/templates/dashboard/verify.html", "utf8"),
  ]);
  await page.route("**/fixture-email-boxes.js", (route) =>
    enhanced ? route.fulfill({ contentType: "text/javascript", body: script }) : route.abort(),
  );
  // Render the actual template's loop and first-cell attributes without a Django server.
  const markup = template
    .replace(/<link rel="stylesheet" href="[^"]+">/, "")
    .replace(/<script type="module" src="[^"]+"><\/script>/,
      '<script type="module" src="/fixture-email-boxes.js"></script>')
    .replace(/\{% for digit in "12345678" %\}([\s\S]*?)\{% endfor %\}/, (_, cell: string) =>
      Array.from({ length: 8 }, (_, i) => cell
        .replaceAll("{{ forloop.counter }}", String(i + 1))
        .replace(/\{% if forloop.first %\}(.*?)\{% else %\}(.*?)\{% endif %\}/g,
          (_match, first: string, rest: string) => i === 0 ? first : rest),
      ).join(""),
    )
    .replace(/\{% if error %\}[\s\S]*?\{% endif %\}/, "")
    .replace(/\{%[^%]*%\}/g, "");
  await page.goto("/support");
  await page.setContent(markup);
  if (enhanced) {
    await expect(page.getByRole("textbox", { name: "Digit 1 of 8" })).toBeVisible();
  }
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
  await page.getByRole("textbox", { name: "Digit 4 of 8" }).evaluate((input) => {
    const data = new DataTransfer();
    data.setData("text/plain", " 0123 4567 ");
    input.dispatchEvent(new ClipboardEvent("paste", {
      clipboardData: data, bubbles: true, cancelable: true,
    }));
  });
  await expect(page.getByRole("textbox", { name: "Digit 1 of 8" })).toHaveValue("0");
  await expect(page.getByRole("textbox", { name: "Digit 8 of 8" })).toHaveValue("7");
  await expect(form).toHaveAttribute("data-code", "01234567");
  await expect(form).toHaveAttribute("data-attempts", "1");
});

test("the actual legacy template allows manual Verify without JavaScript enhancement", async ({ page }) => {
  await loadBoxes(page, false);
  const form = page.locator("#verify-form");
  await expect(page.locator("[data-email-code-boxes] input").first()).toBeDisabled();
  await expect(page.getByRole("textbox", { name: "Verification code" })).toHaveAttribute("inputmode", "numeric");
  await page.getByRole("textbox", { name: "Verification code" }).fill("01234567");
  await page.getByRole("button", { name: "Verify and continue" }).click();
  await expect(form).toHaveAttribute("data-code", "01234567");
  await expect(form).toHaveAttribute("data-attempts", "1");
});


test("legacy email boxes still paste an already issued code without a keyboard switch", async ({ page }) => {
  await loadBoxes(page);
  const digit = page.getByRole("textbox", { name: "Digit 1 of 8" });
  await expect(digit).toHaveAttribute("inputmode", "numeric");
  await expect(page.getByRole("button", { name: "My code includes letters" })).toHaveCount(0);
  await digit.evaluate((input) => {
    const data = new DataTransfer();
    data.setData("text/plain", "ABCD2345");
    input.dispatchEvent(new ClipboardEvent("paste", {
      clipboardData: data, bubbles: true, cancelable: true,
    }));
  });
  await expect(page.locator("#verify-form")).toHaveAttribute("data-code", "ABCD2345");
  await expect(page.locator("#verify-form")).toHaveAttribute("data-attempts", "1");
});


test("legacy MFA can retry the same pasted code after a failed request", async ({ page }) => {
  const script = await readFile("../apps/controlplane/static/dashboard/pasted-verification.js", "utf8");
  await page.route("**/fixture-mfa-retry.js", (route) =>
    route.fulfill({ contentType: "text/javascript", body: script }),
  );
  await page.goto("/support");
  await page.setContent('<form id="mfa-form"><input aria-label="MFA code" data-paste-verification="mfa" required><button type="submit">Verify</button></form><script type="module" src="/fixture-mfa-retry.js"></script>');
  await page.evaluate(() => {
    const form = document.querySelector("form")!;
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      form.dataset.attempts = String(Number(form.dataset.attempts || 0) + 1);
      // mfa-setup.js releases the submission guard after a failed request.
      delete form.dataset.verificationSubmitting;
      form.querySelector("button")!.disabled = false;
    });
  });
  const field = page.getByRole("textbox", { name: "MFA code" });
  const paste = () => field.evaluate((input) => {
    const data = new DataTransfer();
    data.setData("text/plain", "012345");
    input.dispatchEvent(new ClipboardEvent("paste", {
      clipboardData: data, bubbles: true, cancelable: true,
    }));
  });
  await paste();
  await expect(page.locator("#mfa-form")).toHaveAttribute("data-attempts", "1");
  await paste();
  await expect(page.locator("#mfa-form")).toHaveAttribute("data-attempts", "2");
});
