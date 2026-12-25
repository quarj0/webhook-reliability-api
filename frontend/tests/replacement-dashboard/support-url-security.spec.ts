import { expect, test } from "@playwright/test";

if (process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE) {
  test.use({ launchOptions: { executablePath: process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE } });
}

test("support markdown accepts only known public routes and never interprets HTML", async ({ page }) => {
  const content = [
    "[Read docs](/docs#quickstart)",
    "[Send ticket](/support?topic=api#send-message)",
    "[External](https://example.invalid)",
    "[Script](javascript:alert%281%29)",
    "[Network path](//example.invalid)",
    "[Spoofed domain](https://hookstride.com.example.invalid/docs)",
    "[Unapproved page](/docs/../../dashboard)",
    "[Unapproved subpath](/support/ticket)",
    "<img src=x onerror=alert(1)>",
  ].join("\n\n");
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === "/api/support/human") return route.fulfill({ status: 401, json: {} });
    if (url.pathname === "/api/support/ai" && route.request().method() === "POST") {
      return route.fulfill({ contentType: "text/event-stream", body:
        'event: start\ndata: {"conversation":"fixture-token"}\n\nevent: delta\ndata: ' + JSON.stringify({ text: content }) +
        '\n\nevent: done\ndata: {"id":"fixture-message"}\n\n' });
    }
    if (url.pathname.startsWith("/api/support")) return route.fulfill({status:404,json:{}});
    return route.continue();
  });
  await page.goto("/");
  await page.getByRole("button", { name:"Open Hookstride Support" }).click();
  const dialog = page.getByRole("dialog", { name:"Hookstride Support" });
  await dialog.getByRole("button",{name:"Diagnose 402 credit exhaustion"}).click();
  await expect(dialog.getByRole("link",{name:"Read docs"})).toHaveAttribute("href","/docs#quickstart");
  await expect(dialog.getByRole("link",{name:"Send ticket"})).toHaveAttribute("href","/support?topic=api#send-message");
  for (const name of ["External","Script","Network path","Spoofed domain","Unapproved page","Unapproved subpath"]) {
    await expect(dialog.getByText(name,{exact:true})).toBeVisible();
    await expect(dialog.getByRole("link",{name})).toHaveCount(0);
  }
  await expect(dialog.getByText("<img src=x onerror=alert(1)>",{exact:true})).toBeVisible();
  await expect(dialog.locator('.hs-support-markdown img')).toHaveCount(0);
});
