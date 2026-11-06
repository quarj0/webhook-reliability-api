import { expect, test } from "@playwright/test";

test("Hookstride Support streams grounded answers and feedback", async ({ page }) => {
  const token = "signed-test-conversation";
  await page.route("**/api/support/ai", async (route) => {
    const body = route.request().postDataJSON() as { message: string };
    expect(body.message).toContain("destination");
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body:
        'event: start\ndata: {"conversation":"' + token +
        '","references":[{"title":"Incoming webhooks","url":"/docs#inbound-routing"},{"title":"Unsafe external","url":"//evil.example"},{"title":"Script link","url":"javascript:alert(1)"}]}\n\n' +
        'event: delta\ndata: {"text":"Add an HTTPS destination to your project."}\n\n' +
        'event: done\ndata: {"id":"00000000-0000-0000-0000-000000000001"}\n\n',
    });
  });
  await page.route("**/api/support/feedback", async (route) => {
    const body = route.request().postDataJSON() as { helpful: boolean };
    expect(body.helpful).toBe(true);
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ saved: true }),
    });
  });
  await page.goto("/docs");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await expect(page.getByRole("dialog", { name: "Hookstride Support" })).toBeVisible();
  await page.getByRole("textbox", { name: "Your support question" }).fill("How do I add a destination?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("Add an HTTPS destination to your project.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Incoming webhooks" })).toHaveAttribute("href", "/docs#inbound-routing");
  await expect(page.getByRole("link", { name: "Unsafe external" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Script link" })).toHaveCount(0);
  await page.getByRole("button", { name: "Helpful answer", exact: true }).click();
  await expect(page.getByRole("button", { name: "Helpful answer", exact: true })).toHaveAttribute("aria-pressed", "true");
});

test("visitors can create a human escalation without sharing a bearer token", async ({ page }) => {
  await page.route("**/api/support/tickets", async (route) => {
    const headers = route.request().headers();
    expect(headers.authorization).toBeUndefined();
    const input = route.request().postDataJSON() as { category: string; email: string };
    expect(input.category).toBe("billing");
    expect(input.email).toBe("visitor@example.com");
    await route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify({ reference: "HS-123456789ABC", status: "open" }),
    });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("button", { name: /Need a person.*Create a support ticket/ }).click();
  await page.getByRole("combobox", { name: "Category" }).selectOption("billing");
  await page.getByRole("textbox", { name: "Subject" }).fill("Billing status mismatch");
  await page.getByRole("textbox", { name: /Reply email/ }).fill("visitor@example.com");
  await page.getByRole("textbox", { name: "Details" }).fill("The payment was completed but my status did not update.");
  await page.getByRole("button", { name: "Create ticket" }).click();
  await expect(page.getByText("HS-123456789ABC")).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(3);
});

test("support chat handles a failed model response without exposing credentials", async ({ page }) => {
  await page.route("**/api/support/ai", async (route) => {
    await route.fulfill({
      status: 503,
      contentType: "application/json",
      body: JSON.stringify({ detail: "Support is temporarily unavailable." }),
    });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("textbox", { name: "Your support question" }).fill("Why did my webhook fail?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator(".hs-support-messages")).toContainText("Support is temporarily unavailable.");
});


test("support Markdown renders safely without script execution or external links", async ({ page }) => {
  await page.route("**/api/support/ai", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: 'event: start\ndata: {"conversation":"markdown-test","references":[]}\n\n' +
        'event: delta\ndata: ' + JSON.stringify({
          text: "## How to configure\n\n**Add a destination** and use `HTTPS`.\n" +
            "- Check the receiver\n- Inspect delivery history\n\n" +
            "[Public guide](/docs) [Unsafe](javascript:alert(1)) " +
            "[External](https://evil.example/path)\n\n" +
            "<img src=x onerror=alert(1)>\n\n" +
            "```js\nconst status = \"ok\";\n```",
        }) + '\n\n' +
        'event: done\ndata: {"id":"00000000-0000-0000-0000-000000000099"}\n\n',
    });
  });
  await page.goto("/docs");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("textbox", { name: "Your support question" }).fill("How can I configure a destination?");
  await page.getByRole("button", { name: "Send question" }).click();

  const answer = page.locator(".hs-support-markdown").last();
  await expect(answer.getByRole("heading", { name: "How to configure" })).toBeVisible();
  await expect(answer.locator("strong")).toContainText("Add a destination");
  await expect(answer.locator("li")).toHaveCount(2);
  await expect(answer.locator("code")).toContainText(["HTTPS", "const status"]);
  await expect(answer.getByRole("link", { name: "Public guide" })).toHaveAttribute("href", "/docs");
  await expect(answer.getByRole("link", { name: "Unsafe" })).toHaveCount(0);
  await expect(answer.getByRole("link", { name: "External" })).toHaveCount(0);
  await expect(answer.locator("img")).toHaveCount(0);
  await expect(answer).toContainText("<img src=x onerror=alert(1)>");
});

test("support offers help once per session and respects dismissal", async ({ page }) => {
  await page.clock.install();
  await page.goto("/");
  await page.clock.fastForward(16000);
  await expect(page.getByText("Do you need help?")).toBeVisible();
  await page.getByRole("button", { name: "Dismiss support suggestion" }).click();
  await expect(page.getByText("Do you need help?")).toHaveCount(0);
  await page.goto("/docs");
  await page.clock.fastForward(16000);
  await expect(page.getByText("Do you need help?")).toHaveCount(0);
});



test("chat limit offers a working new conversation without reusing the old token", async ({ page }) => {
  const firstToken = "signed-conversation-one";
  let requests = 0;
  await page.route("**/api/support/ai", async (route) => {
    const data = route.request().postDataJSON() as { message: string; conversation?: string };
    requests++;
    if (requests === 2) {
      expect(data.conversation).toBe(firstToken);
      await route.fulfill({
        status: 429,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Start a new support conversation." }),
      });
      return;
    }
    if (requests === 3) expect(data.conversation).toBeUndefined();
    const token = requests === 1 ? firstToken : "signed-conversation-two";
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: "event: start\\ndata: " + JSON.stringify({ conversation: token, references: [] }) +
        "\\n\\n" +
        "event: delta\\ndata: " + JSON.stringify({ text: "Help for chat " + requests }) +
        "\\n\\n" +
        "event: done\\ndata: " + JSON.stringify({
          id: requests === 1
            ? "00000000-0000-0000-0000-000000000011"
            : "00000000-0000-0000-0000-000000000012",
        }) + "\\n\\n",
    });
  });

  await page.goto("/docs");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const input = page.getByRole("textbox", { name: "Your support question" });
  await input.fill("How can I add a destination?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("Help for chat 1")).toBeVisible();
  await expect(page.getByRole("button", { name: "Start a new support chat" })).toBeEnabled();

  await input.fill("What happens after my first delivery?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("This conversation has reached its message limit.")).toBeVisible();
  await page.getByRole("button", { name: "Start a new chat", exact: true }).click();
  await expect(page.getByText("Help for chat 1")).toHaveCount(0);
  await expect(page.getByText("This conversation has reached its message limit.")).toHaveCount(0);
  expect(await page.evaluate(() => sessionStorage.getItem("hookstride:support:public"))).toBeNull();

  await input.fill("How do I retry a failed webhook?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("Help for chat 3")).toBeVisible();
  expect(requests).toBe(3);
});

test("the new-chat header action resets the current conversation", async ({ page }) => {
  await page.route("**/api/support/ai", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: 'event: start\\ndata: {"conversation":"signed-header-chat","references":[]}\\n\\n' +
        'event: delta\\ndata: {"text":"You can inspect delivery history."}\\n\\n' +
        'event: done\\ndata: {"id":"00000000-0000-0000-0000-000000000013"}\\n\\n',
    });
  });
  await page.goto("/docs");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("textbox", { name: "Your support question" }).fill("How do I inspect deliveries?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("You can inspect delivery history.")).toBeVisible();
  await page.getByRole("button", { name: "Start a new support chat" }).click();
  await expect(page.getByText("You can inspect delivery history.")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "How can we help?" })).toBeVisible();
  expect(await page.evaluate(() => sessionStorage.getItem("hookstride:support:public"))).toBeNull();
});
