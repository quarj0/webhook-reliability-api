import { expect, test } from "@playwright/test";
import { safeSupportHref } from "../../src/components/support-markdown";

if (process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE) {
  test.use({ launchOptions: { executablePath: process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE } });
}

test("support markdown accepts only known public routes and never interprets HTML", async ({ page }) => {
  const content = [
    "[Read docs](/docs#quickstart)",
    "[Send ticket](/support?topic=api#send-message)",
    "[Encoded query](https://hookstride.com/docs/?q=%3Cimg%20src%3Dx%3E&q=second+value#section%2Fname)",
    "[Status](https://hookstride.com/status/)",
    "[Credential path](https://user:secret@hookstride.com/#pricing)",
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
  await expect(dialog.getByRole("link",{name:"Encoded query"})).toHaveAttribute("href","/docs?q=%3Cimg%20src%3Dx%3E&q=second+value#section%2Fname");
  await expect(dialog.getByRole("link",{name:"Status"})).toHaveAttribute("href","https://status.hookstride.com/");
  for (const name of ["External","Script","Network path","Spoofed domain","Unapproved page","Unapproved subpath","Credential path"]) {
    await expect(dialog.getByText(name,{exact:true})).toBeVisible();
    await expect(dialog.getByRole("link",{name})).toHaveCount(0);
  }
  await expect(dialog.getByText("<img src=x onerror=alert(1)>",{exact:true})).toBeVisible();
  await expect(dialog.locator('.hs-support-markdown img')).toHaveCount(0);
});

test("canonical support links preserve exact query/fragment syntax without exposing active URLs", () => {
  const cases = [
    ["/support?topic=api#send-message", "/support?topic=api#send-message"],
    ["/support/?topic=account&topic=api&label=a+b%20c#send-message", "/support?topic=account&topic=api&label=a+b%20c#send-message"],
    ["/docs?q=<img>&quote=\"#<tag>\"", "/docs?q=%3Cimg%3E&quote=%22#%3Ctag%3E%22"],
    ["/docs?literal=%252F&reserved=%26%3D#section%2Fname", "/docs?literal=%252F&reserved=%26%3D#section%2Fname"],
    ["/#pricing", "/#pricing"],
    ["/docs/cli#install", "/docs/cli#install"],
    ["/docs/sdks#sdk-python", "/docs/sdks#sdk-python"],
    ["/docs/cli/../../dashboard", null],
    ["https://status.hookstride.com/", "https://status.hookstride.com/"],
    ["https://hookstride.com/status", "https://status.hookstride.com/"],
    ["https://status.hookstride.com/?redirect=other", null],
    ["https://u:p@hookstride.com/#pricing", null],
    ["https://u:p@hookstride.com/docs", null],
    ["javascript:alert(1)", null],
    ["//hookstride.com/docs", null],
    ["/docs/../../dashboard", null],
    ["/support\\ticket", null],
    ["/docs?x=bad\nvalue", null],
  ] as const;
  for (const [input, expected] of cases) {
    expect(safeSupportHref(input), input).toBe(expected);
  }
});

test("contact admission bounds oversized bodies and rejects adversarial malformed email", async ({ request }) => {
  const site = "https://127.0.0.1:3215";
  const contact = {
    name: "Fixture Person",
    topic: "integration",
    message: "Fixture contact submission only.",
    website: "",
  };
  const send = (data: unknown) =>
    request.post(site + "/api/support", {
      headers: { Origin: site, "Content-Type": "application/json" },
      ignoreHTTPSErrors: true,
      data: JSON.stringify(data),
      timeout: 5000,
    });

  // Trigger the previous regex's ambiguous dot search at the accepted size,
  // then attempt a much larger equivalent malformed string. The real route
  // must reject both without forwarding to the loopback support backend.
  for (const email of [
    "a@" + ".".repeat(251) + "@",
    "a@" + ".".repeat(252),
    "a@" + "x".repeat(253),
    "a@@example.invalid",
    "a@.invalid",
    "a@example.",
    "bad address@example.invalid",
    "a@invalid",
    "a@" + ".".repeat(20_000),
  ]) {
    const response = await send({ ...contact, email });
    expect(response.status(), email.length + " malformed email").toBe(400);
    expect(await response.json()).toEqual({
      detail: "Check the name, email, topic and message, then try again.",
    });
  }
  const oversized = await send({ ...contact, email: "a@" + ".".repeat(32_768) });
  expect(oversized.status()).toBe(413);
  expect(await oversized.json()).toEqual({ detail: "Request too long." });

  // The isolated backend explicitly acknowledges this fixture: valid normal
  // input still travels through the production HTTPS origin guard and relay.
  const accepted = await send({ ...contact, email: "person+tag@example.invalid" });
  expect(accepted.status()).toBe(201);
  expect(await accepted.json()).toEqual({ detail: "Fixture contact accepted." });

  // A completely escaped 4,000-character valid message remains within the
  // documented streaming byte budget.
  const maximum = await request.post(site + "/api/support", {
    headers: { Origin: site, "Content-Type": "application/json" },
    ignoreHTTPSErrors: true,
    data: JSON.stringify({
      ...contact, email: "person+tag@example.invalid", message: "é".repeat(4000),
    }).replaceAll("é", "\\u00e9"),
    timeout: 5000,
  });
  expect(maximum.status()).toBe(201);
});
