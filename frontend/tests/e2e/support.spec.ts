import { expect, test } from "@playwright/test";

for (const interruptedLookup of [false, true]) {
  test(
    "delete saved conversations and clear browser state: " +
      (interruptedLookup ? "interrupted lookup" : "expired token"),
    async ({ page }) => {
      let deleted = false;
      let deletes = 0;
      await page.route("**/api/support/ai**", async (route) => {
        const url = new URL(route.request().url());
        if (route.request().method() === "DELETE") {
          deletes++;
          expect(route.request().postDataJSON().conversation).toBe(
            "renewed-history-token",
          );
          deleted = true;
          await route.fulfill({ json: { deleted: 1 } });
        } else if (url.searchParams.get("history") === "1") {
          await route.fulfill({
            json: {
              conversations: deleted
                ? []
                : [
                    {
                      conversation: "renewed-history-token",
                      title: "A".repeat(150),
                      updated_at: "2026-11-12T05:00:00Z",
                    },
                  ],
            },
          });
        } else if (deleted) {
          if (interruptedLookup) await route.abort();
          else
            await route.fulfill({
              status: 403,
              json: { detail: "Conversation unavailable." },
            });
        } else {
          await route.fulfill({
            json: {
              conversation: "active-token",
              messages: [
                {
                  id: "saved",
                  role: "assistant",
                  content: "Private saved response",
                },
              ],
            },
          });
        }
      });
      await page.goto("/support");
      await page
        .getByRole("button", { name: "Open Hookstride Support" })
        .click();
      await expect(page.getByText("Private saved response")).toBeVisible();
      await page.getByRole("button", { name: "Conversation history" }).click();
      const remove = page.getByRole("button", {
        name: /^Delete conversation:/,
      });
      await expect(remove).toBeVisible();
      for (const width of [320, 390, 768]) {
        await page.setViewportSize({ width, height: 900 });
        expect(
          await page.evaluate(
            () => document.documentElement.scrollWidth - innerWidth,
          ),
        ).toBeLessThanOrEqual(3);
        const bounds = await remove.boundingBox();
        expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(width);
      }
      page.once("dialog", (dialog) => dialog.dismiss());
      await remove.click();
      expect(deletes).toBe(0);
      page.once("dialog", (dialog) => dialog.accept());
      await remove.click();
      await expect.poll(() => deletes).toBe(1);
      await expect(page.getByText("Private saved response")).toHaveCount(0);
      await expect.poll(() =>
        page.evaluate(() => sessionStorage.getItem("hookstride:support:public")),
      ).toBeNull();
      await page.reload();
      await page
        .getByRole("button", { name: "Open Hookstride Support" })
        .click();
      await expect(page.getByText("Private saved response")).toHaveCount(0);
    },
  );
}

test("clear history is scoped and a failed deletion keeps the saved conversation visible", async ({
  page,
}) => {
  let attempts = 0;
  await page.route("**/api/support/ai**", async (route) => {
    if (route.request().method() === "DELETE") {
      attempts++;
      expect(route.request().postDataJSON()).toEqual({ clear_history: true });
      await route.fulfill({ status: 503, json: { detail: "Unavailable" } });
    } else if (
      new URL(route.request().url()).searchParams.get("history") === "1"
    ) {
      await route.fulfill({
        json: {
          conversations: [
            {
              conversation: "history-token",
              title: "Keep this conversation",
              updated_at: "2026-11-12T05:00:00Z",
            },
          ],
        },
      });
    } else await route.fulfill({ json: { messages: [] } });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("button", { name: "Conversation history" }).click();
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Clear this history" }).click();
  await expect.poll(() => attempts).toBe(1);
  await expect(
    page.getByRole("button", { name: /^Keep this conversation/ }),
  ).toBeVisible();
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "Could not confirm deletion" })
      .first(),
  ).toBeVisible();
});

test("Hookstride Support streams grounded answers and feedback", async ({
  page,
}) => {
  const token = "signed-test-conversation";
  await page.route("**/api/support/ai", async (route) => {
    const body = route.request().postDataJSON() as { message: string };
    expect(body.message).toContain("destination");
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body:
        'event: start\ndata: {"conversation":"' +
        token +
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
  await expect(
    page.getByRole("dialog", { name: "Hookstride Support" }),
  ).toBeVisible();
  await page
    .getByRole("textbox", { name: "Your support question" })
    .fill("How do I add a destination?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(
    page.getByText("Add an HTTPS destination to your project."),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Incoming webhooks" }),
  ).toHaveAttribute("href", "/docs#inbound-routing");
  await expect(page.getByRole("link", { name: "Unsafe external" })).toHaveCount(
    0,
  );
  await expect(page.getByRole("link", { name: "Script link" })).toHaveCount(0);
  await page
    .getByRole("button", { name: "Helpful answer", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Helpful answer", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
});

test("visitors can create a human escalation without sharing a bearer token", async ({
  page,
}) => {
  await page.route("**/api/support/tickets", async (route) => {
    const headers = route.request().headers();
    expect(headers.authorization).toBeUndefined();
    const input = route.request().postDataJSON() as {
      category: string;
      email: string;
    };
    expect(input.category).toBe("other");
    expect(input.email).toBe("visitor@example.com");
    await route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify({ reference: "HS-123456789ABC", status: "open" }),
    });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page
    .getByRole("button", { name: "Talk to a human" })
    .click();
  await expect(page.getByRole("combobox", { name: "Category" })).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "Subject" })).toHaveCount(0);
  await page
    .getByRole("textbox", { name: /Reply email/ })
    .fill("visitor@example.com");
  await page
    .getByRole("textbox", { name: "Your message" })
    .fill("The payment was completed but my status did not update.");
  await page.getByRole("button", { name: "Send to support" }).click();
  await expect(page.getByText("HS-123456789ABC")).toBeVisible();
  await expect(page.getByText("No agent has joined this chat.", { exact: false })).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(3);
});

test("support chat handles a failed model response without exposing credentials", async ({
  page,
}) => {
  await page.route("**/api/support/ai", async (route) => {
    await route.fulfill({
      status: 503,
      contentType: "application/json",
      body: JSON.stringify({ detail: "Support is temporarily unavailable." }),
    });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page
    .getByRole("textbox", { name: "Your support question" })
    .fill("Why did my webhook fail?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator(".hs-support-messages")).toContainText(
    "Support is temporarily unavailable.",
  );
});

test("support Markdown renders safely without script execution or external links", async ({
  page,
}) => {
  await page.route("**/api/support/ai", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body:
        'event: start\ndata: {"conversation":"markdown-test","references":[]}\n\n' +
        "event: delta\ndata: " +
        JSON.stringify({
          text:
            "## How to configure\n\n**Add a destination** and use `HTTPS`.\n" +
            "- Check the receiver\n- Inspect delivery history\n\n" +
            "[Public guide](/docs) [Integrations](/integrations) [Status](/status) " +
            "[Pricing](/#pricing) [Unsafe](javascript:alert(1)) " +
            "[External](https://evil.example/path)\n\n" +
            "| Feature | Supported |\n| --- | --- |\n" +
            "| Incoming webhook verification | **Stripe, Paystack, GitHub and custom HMAC** |\n" +
            "| Unsafe markup | <svg onload=alert(1)> |\n\n" +
            "<img src=x onerror=alert(1)>\n\n" +
            '```js\nconst status = "ok";\n```',
        }) +
        "\n\n" +
        'event: done\ndata: {"id":"00000000-0000-0000-0000-000000000099"}\n\n',
    });
  });
  await page.goto("/docs");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page
    .getByRole("textbox", { name: "Your support question" })
    .fill("How can I configure a destination?");
  await page.getByRole("button", { name: "Send question" }).click();

  const answer = page.locator(".hs-support-markdown").last();
  await expect(
    answer.getByRole("heading", { name: "How to configure" }),
  ).toBeVisible();
  await expect(answer.locator("strong")).toHaveText([
    "Add a destination",
    "Stripe, Paystack, GitHub and custom HMAC",
  ]);
  await expect(answer.locator("li")).toHaveCount(2);
  await expect(answer.locator("code")).toContainText(["HTTPS", "const status"]);
  await expect(
    answer.getByRole("link", { name: "Public guide" }),
  ).toHaveAttribute("href", "/docs");
  await expect(
    answer.getByRole("link", { name: "Integrations" }),
  ).toHaveAttribute("href", "/integrations");
  await expect(answer.getByRole("link", { name: "Status" })).toHaveAttribute(
    "href",
    "https://status.hookstride.com/",
  );
  await expect(answer.getByRole("link", { name: "Pricing" })).toHaveAttribute(
    "href",
    "/#pricing",
  );
  const table = answer.getByRole("table");
  await expect(table.getByRole("columnheader")).toContainText([
    "Feature",
    "Supported",
  ]);
  await expect(table.getByRole("row")).toHaveCount(3);
  await expect(table).toContainText("Incoming webhook verification");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((value) => {
      document.documentElement.dataset.theme = value;
    }, theme);
    const contrast = await answer.locator("p, h4, li, a, code, th, td").evaluateAll((nodes) => {
      const rgb = (value: string) => (value.match(/[\d.]+/g) || []).map(Number);
      const luminance = (channels: number[]) => {
        const linear = channels.slice(0, 3).map((channel) => {
          const c = channel / 255;
          return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
        });
        return linear[0] * 0.2126 + linear[1] * 0.7152 + linear[2] * 0.0722;
      };
      return nodes.map((node) => {
        const foreground = rgb(getComputedStyle(node).color);
        let background: number[] = [];
        for (let current: Element | null = node; current; current = current.parentElement) {
          const candidate = rgb(getComputedStyle(current).backgroundColor);
          if (candidate.length === 3 || candidate[3] === 1) {
            background = candidate;
            break;
          }
        }
        const a = luminance(foreground);
        const b = luminance(background);
        return { text: node.textContent?.slice(0, 60), ratio: (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05) };
      });
    });
    for (const item of contrast) {
      expect(Number.isFinite(item.ratio), theme + ": " + item.text).toBe(true);
      expect(item.ratio, theme + ": " + item.text).toBeGreaterThanOrEqual(4.5);
    }
  }

  await expect(answer.locator("svg")).toHaveCount(0);
  await page.setViewportSize({ width: 360, height: 800 });
  const tableBounds = await answer
    .locator(".hs-support-table-scroll")
    .boundingBox();
  expect(tableBounds).not.toBeNull();
  expect(tableBounds!.x + tableBounds!.width).toBeLessThanOrEqual(360);
  await expect(answer.getByRole("link", { name: "Unsafe" })).toHaveCount(0);
  await expect(answer.getByRole("link", { name: "External" })).toHaveCount(0);
  await expect(answer.locator("img")).toHaveCount(0);
  await expect(answer).toContainText("<img src=x onerror=alert(1)>");
});

test("support offers help once per session and respects dismissal", async ({
  page,
}) => {
  await page.clock.install();
  await page.goto("/");
  await expect(
    page.getByRole("button", { name: "Open Hookstride Support" }),
  ).toBeVisible();
  // The button is server-rendered, so its visibility alone does not prove that
  // the client effect has scheduled the 15-second timer. Advance in bounded
  // virtual steps until the actual widget renders its suggestion.
  await page.bringToFront();
  await expect.poll(() => page.evaluate(() => document.visibilityState)).toBe("visible");
  const notice = page.getByRole("complementary", {
    name: "Cookie information",
  });
  const suggestion = page.locator(".hs-support-nudge");
  await expect(notice).toBeVisible();
  let attempts = 0;
  await expect.poll(async () => {
    if (attempts++ < 8) await page.clock.runFor(5000);
    return suggestion.count();
  }, { timeout: 10_000 }).toBe(1);
  // The real suggestion exists, but first-visit information takes priority.
  await expect(suggestion).toBeHidden();
  await notice.getByRole("button", { name: "Got it" }).click();
  await expect(page.getByText("Do you need help?")).toBeVisible();
  await page
    .getByRole("button", { name: "Dismiss support suggestion" })
    .click();
  await expect(suggestion).toHaveCount(0);
  await expect.poll(() => page.evaluate(() =>
    sessionStorage.getItem("hookstride:support:nudge-dismissed"),
  )).toBe("1");
  await page.goto("/docs");
  await page.clock.runFor(16000);
  await expect(suggestion).toHaveCount(0);
  expect(await page.evaluate(() =>
    sessionStorage.getItem("hookstride:support:nudge-dismissed"),
  )).toBe("1");
});

test("support can start a new chat after the current conversation reaches its limit", async ({
  page,
}) => {
  const requests: Array<{ message: string; conversation?: string }> = [];
  await page.route("**/api/support/ai", async (route) => {
    const body = route.request().postDataJSON() as {
      message: string;
      conversation?: string;
    };
    requests.push(body);
    if (requests.length === 2) {
      await route.fulfill({
        status: 429,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Start a new support conversation." }),
      });
      return;
    }
    const token =
      requests.length === 1 ? "first-conversation" : "second-conversation";
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body:
        "event: start\ndata: " +
        JSON.stringify({ conversation: token, references: [] }) +
        "\n\n" +
        "event: delta\ndata: " +
        JSON.stringify({
          text: requests.length === 1 ? "First reply." : "Fresh reply.",
        }) +
        "\n\n" +
        'event: done\ndata: {"id":"00000000-0000-0000-0000-000000000011"}\n\n',
    });
  });

  await page.goto("/docs");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const textbox = page.getByRole("textbox", { name: "Your support question" });
  await textbox.fill("How do I add a destination?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("First reply.")).toBeVisible();

  await textbox.fill("Another question about the destination");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator(".hs-support-messages")).toContainText(
    "Start a new support conversation.",
  );
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page.getByText("First reply.")).toHaveCount(0);
  await expect(textbox).toHaveValue("");
  expect(
    await page.evaluate(() =>
      sessionStorage.getItem("hookstride:support:public"),
    ),
  ).toBeNull();

  await textbox.fill("Help me with webhook delivery");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.getByText("Fresh reply.")).toBeVisible();
  expect(requests).toHaveLength(3);
  expect(requests[0].conversation).toBeUndefined();
  expect(requests[1].conversation).toBe("first-conversation");
  expect(requests[2].conversation).toBeUndefined();
  expect(
    await page.evaluate(() =>
      sessionStorage.getItem("hookstride:support:public"),
    ),
  ).toBe("second-conversation");
});

test("new chat prevents an old pending history request from restoring messages", async ({
  page,
}) => {
  await page.addInitScript(() =>
    sessionStorage.setItem("hookstride:support:public", "old-conversation"),
  );
  let releaseHistory: (() => void) | undefined;
  await page.route("**/api/support/ai?conversation=*", async (route) => {
    await new Promise<void>((resolve) => {
      releaseHistory = resolve;
    });
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        messages: [
          { id: "old-message", role: "assistant", content: "Old history" },
        ],
      }),
    });
  });
  await page.goto("/docs");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await expect(page.getByRole("button", { name: "New chat" })).toBeVisible();
  await expect.poll(() => Boolean(releaseHistory)).toBe(true);
  await page.getByRole("button", { name: "New chat" }).click();
  expect(
    await page.evaluate(() =>
      sessionStorage.getItem("hookstride:support:public"),
    ),
  ).toBeNull();
  // The old GET may still resolve after the user has explicitly reset the chat.
  releaseHistory?.();
  await expect(page.getByText("Old history")).toHaveCount(0);
  await expect(page.getByText("How can we help?")).toBeVisible();
});

test("human escalation from chat opens a reviewable ticket linked to conversation", async ({
  page,
}) => {
  let writes = 0;
  await page.route("**/api/support/tickets", async (route) => {
    writes++;
    await route.fulfill({ status: 500, body: "Unexpected write" });
  });
  await page.route("**/api/support/ai", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body:
        'event: start\ndata: {"conversation":"human-escalation","references":[]}\n\n' +
        'event: action\ndata: {"kind":"ticket"}\n\n' +
        'event: delta\ndata: {"text":"I can connect you with support."}\n\n' +
        'event: done\ndata: {"id":"00000000-0000-0000-0000-000000000032"}\n\n',
    });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page
    .getByRole("textbox", { name: "Your support question" })
    .fill("I need human support");
  await page.getByRole("button", { name: "Send question" }).click();
  await page.getByRole("button", { name: "Contact a person" }).click();
  await expect(page.getByRole("checkbox", {name: /Attach this conversation/})).toBeChecked();
  await expect(page.getByRole("textbox", { name: "Your message" })).toHaveValue("");
  expect(writes).toBe(0);
});

test("support selects an authorized project before answering account questions", async ({
  page,
}) => {
  const projectId = "11111111-1111-4111-8111-111111111111";
  const requests: Array<{ project_id?: string }> = [];
  await page.route("**/api/support/projects", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        projects: [
          {
            id: projectId,
            name: "Production",
            account_name: "Testing",
            is_active: true,
          },
        ],
      }),
    });
  });
  await page.route("**/api/support/ai", async (route) => {
    const payload = route.request().postDataJSON() as { project_id?: string };
    requests.push(payload);
    const scoped = payload.project_id === projectId;
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body:
        'event: start\ndata: {"conversation":"project-choice","references":[]}\n\n' +
        (scoped ? "" : 'event: action\ndata: {"kind":"select_project"}\n\n') +
        "event: delta\ndata: " +
        JSON.stringify({
          text: scoped
            ? "I checked Production in Testing."
            : "Choose a project first.",
        }) +
        "\n\n" +
        'event: done\ndata: {"id":"00000000-0000-0000-0000-000000000033"}\n\n',
    });
  });
  await page.goto("/docs");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page
    .getByRole("textbox", { name: "Your support question" })
    .fill("How many destinations do I have?");
  await page.getByRole("button", { name: "Send question" }).click();
  await page.getByRole("button", { name: "Choose a project →" }).click();
  await expect(
    page.getByRole("heading", { name: "Choose a project" }),
  ).toBeVisible();
  await page.getByRole("button", { name: /Production/ }).click();
  const input = page.getByRole("textbox", { name: "Your support question" });
  await input.fill("Which project did you check?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(
    page.getByText("I checked Production in Testing."),
  ).toBeVisible();
  expect(requests[0].project_id).toBeUndefined();
  expect(requests[1].project_id).toBe(projectId);
});

test("support opens with keyboard focus, keeps narrow controls in view and restores focus", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 600 });
  await page.goto("/support");
  const launcher = page.getByRole("button", { name: "Open Hookstride Support" });
  await launcher.focus();
  await launcher.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  await expect(dialog.getByRole("heading", { name: "Hookstride Support" })).toBeFocused();
  await expect(dialog.getByRole("log", { name: "Support conversation" })).toBeVisible();
  await expect(dialog.getByRole("textbox", { name: "Your support question" })).toBeInViewport();
  const options = dialog.getByRole("group", { name: "More support options" });
  await expect(options.getByRole("button", { name: "Talk to a human" })).toBeInViewport();
  await dialog.getByRole("button", { name: "Conversation history" }).press("Enter");
  await expect(dialog.getByLabel("Conversation history", { exact: true })).toBeVisible();
  const handoff = options.getByRole("button", { name: "Talk to a human" });
  await expect(handoff).toBeInViewport();
  await handoff.press("Enter");
  await expect(dialog.getByRole("heading", { name: "Contact a person" })).toBeFocused();
  await expect(dialog.getByText("Our team can reply by email.", { exact: false })).toBeVisible();
  const bounds = await dialog.boundingBox();
  expect(bounds).not.toBeNull();
  expect(bounds!.x).toBeGreaterThanOrEqual(0);
  expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(320);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(launcher).toBeFocused();
});

test("human support request starts blank and retains guest details after a failed submission", async ({ page }) => {
  await page.route("**/api/support/ai**", route => route.fulfill({ json: { messages: [] } }));
  let attempts = 0;
  await page.route("**/api/support/tickets", route => route.fulfill(++attempts === 1
    ? { status: 422, json: { detail: "Please check your request and try again." } }
    : { status: 201, json: { reference: "HS-UXTEST" } }));
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  await dialog.getByRole("button", { name: "Talk to a human" }).click();
  const details = dialog.getByRole("textbox", { name: "Your message" });
  await expect(details).toHaveValue("");
  await details.fill("I expected my webhook to be delivered.");
  await dialog.getByRole("textbox", { name: /Reply email/ }).fill("guest@example.com");
  const submit = dialog.getByRole("button", { name: "Send to support" });
  await submit.click();
  await expect(dialog.getByRole("alert")).toContainText("Please check your request");
  await expect(details).toHaveValue("I expected my webhook to be delivered.");
  await submit.click();
  await expect(dialog.getByRole("status")).toContainText("HS-UXTEST");
  expect(attempts).toBe(2);
});

test("human support respects clearing the conversation attachment option", async ({ page }) => {
  await page.route("**/api/support/ai**", route => route.fulfill({
    json: { conversation: "test-existing-chat", messages: [
      { id: "original", role: "user", content: "My webhook timed out." },
    ] },
  }));
  let submitted = false;
  await page.route("**/api/support/tickets", async (route) => {
    submitted = true;
    expect(route.request().postDataJSON()).not.toHaveProperty("conversation");
    await route.fulfill({ status: 201, json: { reference: "HS-DETACHED" } });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  await expect(dialog.getByText("My webhook timed out.")).toBeVisible();
  await dialog.getByRole("button", { name: "Talk to a human" }).click();
  const attach = dialog.getByRole("checkbox", { name: /Attach this conversation/ });
  await expect(attach).toBeChecked();
  await attach.uncheck();
  await dialog.getByRole("textbox", { name: "Your message" }).fill("My webhook timed out with a response of 504.");
  await dialog.getByRole("textbox", { name: /Reply email/ }).fill("guest@example.com");
  await dialog.getByRole("button", { name: "Send to support" }).click();
  await expect(dialog.getByRole("status")).toContainText("HS-DETACHED");
  expect(submitted).toBe(true);
});

test("public contact form reports errors and success beside the submit button", async ({ page }) => {
  let attempts = 0;
  await page.route("**/api/support", route => route.fulfill(++attempts === 1
    ? { status: 422, json: { detail: "Please check the details." } }
    : { status: 201, json: {} }));
  await page.goto("/support");
  const form = page.locator("#contact-form");
  await form.getByRole("textbox", { name: "Full name" }).fill("Test Visitor");
  await form.getByRole("textbox", { name: "Email" }).fill("guest@example.com");
  const msg = form.getByRole("textbox", { name: "Message" });
  await msg.fill("Please help with a webhook delivery issue.");
  const send = form.getByRole("button", { name: "Send message" });
  await send.click();
  await expect(form.getByRole("alert")).toContainText("Please check the details");
  await expect(msg).toHaveValue("Please help with a webhook delivery issue.");
  await send.click();
  await expect(form.getByRole("status")).toContainText("Your message has been submitted.");
  await expect(msg).toHaveValue("");
});

test("support closes on outside click without clearing the conversation", async ({
  page,
}) => {
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await expect(
    page.getByRole("dialog", { name: "Hookstride Support" }),
  ).toBeVisible();
  await page.locator("body").click({ position: { x: 30, y: 30 } });
  await expect(
    page.getByRole("dialog", { name: "Hookstride Support" }),
  ).toHaveCount(0);
});

test("support recovers latest authenticated conversation after refresh", async ({
  page,
}) => {
  const token = "restored-conversation-token";
  let getCount = 0;
  await page.route("**/api/support/ai?*", async (route) => {
    getCount++;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        conversation: token,
        messages: [
          { id: "past-1", role: "user", content: "Where is my project ID?" },
          { id: "past-2", role: "assistant", content: "Project ID: example" },
        ],
      }),
    });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await expect(page.locator(".hs-support-messages")).toContainText(
    "Project ID: example",
  );
  await page.reload();
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await expect(page.locator(".hs-support-messages")).toContainText(
    "Project ID: example",
  );
  expect(getCount).toBeGreaterThanOrEqual(2);
});

test("support removes bogus bash prefix from inline commands", async ({
  page,
}) => {
  await page.route("**/api/support/ai", async (route) => {
    const frames = [
      "event: start",
      "data: " +
        JSON.stringify({ conversation: "format-example", references: [] }),
      "",
      "event: delta",
      "data: " +
        JSON.stringify({ text: "Run `bash uv tool install hookstride-cli`." }),
      "",
      "event: done",
      "data: " + JSON.stringify({ id: "format-done" }),
      "",
      "",
    ];
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: frames.join("\n"),
    });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page
    .getByRole("textbox", { name: "Your support question" })
    .fill("How do I install it?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator(".hs-support-markdown code").last()).toHaveText(
    "uv tool install hookstride-cli",
  );
});

test("support history icon lists and reopens a previous conversation", async ({
  page,
}) => {
  await page.route("**/api/support/ai?*", async (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get("history") === "1") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          conversations: [
            {
              conversation: "previous-signed-conversation",
              title: "Where is my source ID?",
              updated_at: "2026-11-09T15:00:00Z",
            },
          ],
        }),
      });
      return;
    }
    if (
      url.searchParams.get("conversation") === "previous-signed-conversation"
    ) {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          conversation: "previous-signed-conversation",
          messages: [
            {
              id: "old-question",
              role: "user",
              content: "Where is my source ID?",
            },
            {
              id: "old-answer",
              role: "assistant",
              content: "Source ID: 11111111-1111-4111-8111-111111111111",
            },
          ],
        }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ messages: [] }),
    });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("button", { name: "Conversation history" }).click();
  await expect(page.getByLabel("Conversation history")).toContainText(
    "Where is my source ID?",
  );
  await page.getByRole("button", { name: /^Where is my source ID/ }).click();
  await expect(
    page.getByRole("dialog", { name: "Hookstride Support" }),
  ).toContainText("Source ID: 11111111-1111-4111-8111-111111111111");
  await expect
    .poll(() =>
      page.evaluate(() => sessionStorage.getItem("hookstride:support:public")),
    )
    .toBe("previous-signed-conversation");
});

test("support preserves an ID request when a project is selected", async ({
  page,
}) => {
  const projectId = "11111111-1111-4111-8111-111111111111";
  await page.route("**/api/support/projects", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        projects: [
          {
            id: projectId,
            name: "Production",
            account_name: "Workspace",
            is_active: true,
          },
        ],
      }),
    });
  });
  await page.route("**/api/support/ai", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body:
        'event: start\ndata: {"conversation":"choose-project-test","references":[]}\n\n' +
        'event: delta\ndata: {"text":"Which project contains the source?"}\n\n' +
        'event: action\ndata: {"kind":"select_project"}\n\n' +
        'event: done\ndata: {"id":"00000000-0000-0000-0000-000000000023"}\n\n',
    });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const question = page.getByRole("textbox", { name: "Your support question" });
  await question.fill("what is my source id");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(
    page.getByRole("button", { name: "Choose a project →" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Choose a project →" }).click();
  await page.getByRole("button", { name: /Production/ }).click();
  await expect(question).toHaveValue("what is my source id");
});

test("support accepts one-character choices without losing the active conversation", async ({
  page,
}) => {
  const requests: Array<{ message: string; conversation?: string }> = [];
  await page.route("**/api/support/ai", async (route) => {
    const request = route.request().postDataJSON() as {
      message: string;
      conversation?: string;
    };
    requests.push(request);
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body:
        "event: start\ndata: " +
        JSON.stringify({
          conversation: "numeric-choice-test",
          references: [],
        }) +
        "\n\n" +
        "event: delta\ndata: " +
        JSON.stringify({
          text:
            request.message === "1"
              ? "Source ID: selected"
              : "Which source? 1. Production",
        }) +
        "\n\n" +
        "event: done\ndata: " +
        JSON.stringify({
          id:
            requests.length === 1
              ? "00000000-0000-0000-0000-000000000024"
              : "00000000-0000-0000-0000-000000000025",
        }) +
        "\n\n",
    });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const question = page.getByRole("textbox", { name: "Your support question" });
  await question.fill("what is my source id");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator(".hs-support-messages")).toContainText(
    "Which source?",
  );
  await question.fill("1");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator(".hs-support-messages")).toContainText(
    "Source ID: selected",
  );
  expect(requests[1]).toEqual({
    message: "1",
    conversation: "numeric-choice-test",
  });
});

test("support discards a saved project when membership is no longer available", async ({
  page,
}) => {
  const staleId = "11111111-1111-4111-8111-111111111111";
  await page.addInitScript((id) => {
    sessionStorage.setItem("hookstride:support:selected-project", id);
  }, staleId);
  await page.route("**/api/support/projects", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ projects: [] }),
    });
  });
  await page.goto("/support");
  await expect
    .poll(() =>
      page.evaluate(() =>
        sessionStorage.getItem("hookstride:support:selected-project"),
      ),
    )
    .toBeNull();
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await expect(
    page.getByRole("button", { name: "Choose a project", exact: true }),
  ).toHaveCount(0);
});

test("a saved project must be verified before Support can submit a question", async ({
  page,
}) => {
  const savedId = "11111111-1111-4111-8111-111111111111";
  await page.addInitScript((id) => {
    sessionStorage.setItem("hookstride:support:selected-project", id);
  }, savedId);
  let releaseProject: (() => void) | undefined;
  await page.route("**/api/support/projects", async (route) => {
    await new Promise<void>((resolve) => {
      releaseProject = resolve;
    });
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        projects: [
          {
            id: savedId,
            name: "Production",
            account_name: "Workspace",
            is_active: true,
          },
        ],
      }),
    });
  });
  await page.route("**/api/support/ai?*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ messages: [] }),
    });
  });
  const posted: Array<{ message: string; project_id?: string }> = [];
  await page.route("**/api/support/ai", async (route) => {
    posted.push(route.request().postDataJSON());
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body:
        "event: start\ndata: " +
        JSON.stringify({
          conversation: "correctly-scoped-token",
          references: [],
        }) +
        "\n\n" +
        'event: delta\ndata: {"text":"Scoped reply."}\n\n' +
        'event: done\ndata: {"id":"00000000-0000-0000-0000-000000000026"}\n\n',
    });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const question = page.getByRole("textbox", { name: "Your support question" });
  await expect.poll(() => Boolean(releaseProject)).toBe(true);
  await expect(question).toBeDisabled();
  await expect(
    page.getByRole("button", { name: "Send question" }),
  ).toBeDisabled();
  expect(posted).toHaveLength(0);
  releaseProject?.();
  await expect(question).toBeEnabled();
  await question.fill("what is my source id");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(page.locator(".hs-support-messages")).toContainText(
    "Scoped reply.",
  );
  expect(posted).toEqual([
    { message: "what is my source id", project_id: savedId },
  ]);
});

test("a failed saved-project check cannot silently start a public conversation", async ({
  page,
}) => {
  const savedId = "11111111-1111-4111-8111-111111111111";
  await page.addInitScript((id) => {
    sessionStorage.setItem("hookstride:support:selected-project", id);
  }, savedId);
  await page.route("**/api/support/projects", async (route) => {
    await route.fulfill({
      status: 503,
      contentType: "application/json",
      body: JSON.stringify({ detail: "Temporary failure" }),
    });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const question = page.getByRole("textbox", { name: "Your support question" });
  await expect(
    page.getByRole("alert").filter({
      hasText: "We couldn’t verify your saved project.",
    }),
  ).toBeVisible();
  await expect(question).toBeDisabled();
  await expect
    .poll(() =>
      page.evaluate(() =>
        sessionStorage.getItem("hookstride:support:selected-project"),
      ),
    )
    .toBe(savedId);
  await page
    .getByRole("button", { name: "Continue without a project" })
    .click();
  await expect(question).toBeEnabled();
  expect(
    await page.evaluate(() =>
      sessionStorage.getItem("hookstride:support:selected-project"),
    ),
  ).toBeNull();
});

test("human support entry does not wait for saved project validation", async ({
  page,
}) => {
  const id = "11111111-1111-4111-8111-111111111111";
  await page.addInitScript((saved) => {
    sessionStorage.setItem("hookstride:support:selected-project", saved);
  }, id);
  let release: (() => void) | undefined;
  await page.route("**/api/support/projects", async (route) => {
    await new Promise<void>((resolve) => {
      release = resolve;
    });
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        projects: [{ id, is_active: true, name: "Saved project" }],
      }),
    });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await expect.poll(() => Boolean(release)).toBe(true);
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  await expect(dialog.getByRole("button", { name: "Choose a project", exact: true })).toHaveCount(0);
  await dialog.getByRole("button", { name: "Talk to a human" }).click();
  await expect(dialog.getByRole("heading", { name: "Contact a person" })).toBeVisible();
  release?.();
  await expect(
    page.getByRole("button", { name: "Choose a project", exact: true }),
  ).toHaveCount(0);
  await expect(page.locator(".hs-support")).toHaveAttribute("data-scope", id);
  await expect(dialog.getByRole("heading", { name: "Contact a person" })).toBeVisible();
});

for (const unreadStatus of [404, 200]) {
  test(`support falls back to regular tickets on an incompatible inbox (${unreadStatus})`, async ({
    page,
  }) => {
    const ticketId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
    const reference = "HS-LEGACY123456";
    let inboxRequests = 0;
    await page.route("**/api/support/ai**", (route) =>
      route.fulfill({
        json: {
          conversation: "legacy-chat",
          human_ticket_id: ticketId,
          messages: [{ id: "recent", role: "user", content: "A delivery failed." }],
        },
      }),
    );
    await page.route("**/api/support/human?**", async (route) => {
      const url = new URL(route.request().url());
      if (!url.searchParams.has("unread")) inboxRequests++;
      await route.fulfill({
        status: unreadStatus,
        json: unreadStatus === 404 ? { detail: "Not found." } : { unread_count: 0 },
      });
    });
    await page.route("**/api/support/tickets", (route) => {
      expect(route.request().postDataJSON().inbox_version).toBeUndefined();
      return route.fulfill({ status: 201, json: { reference, status: "open" } });
    });
    await page.goto("/support");
    const probe = page.waitForResponse("**/api/support/human?unread=1");
    await page.getByRole("button", { name: "Open Hookstride Support" }).click();
    expect((await probe).status()).toBe(unreadStatus);
    const widget = page.getByRole("dialog", { name: "Hookstride Support" });
    await expect(widget.getByText("A delivery failed.")).toBeVisible();
    await expect(widget.getByRole("button", { name: /My support tickets/ })).toHaveCount(0);
    await widget.getByRole("button", { name: "Talk to a human" }).click();
    await widget.getByRole("textbox", { name: "Your message" }).fill("Please investigate my delivery.");
    await widget.getByRole("button", { name: "Send to support" }).click();
    await expect(widget.getByText(reference, { exact: true })).toBeVisible();
    expect(inboxRequests).toBe(0);
  });
}

test("human support thread keeps ticket reference, replies, reopening and email escalation connected", async ({ page }) => {
  const id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const reference = "HS-AAAAAAAAAAAA";
  let status = "open";
  let emailRequired = false;
  let rating: number | null = null;
  let version = "2026-11-30T04:00:00Z";
  let unread = true;
  let unreadStatus = 200;
  let authLossResponses = 0;
  let posted = 0;
  let presenceVersion: number | undefined;
  let heartbeatCount = 0;
  await page.addInitScript(() => {
    document.hasFocus = () => document.documentElement.dataset.testFocused !== "no";
    Object.defineProperty(document, "hidden", {get: () => document.documentElement.dataset.testHidden === "yes"});
  });
  await page.clock.install();
  const messages = [{id: "1", role: "human", content: "We are investigating your issue.", created_at: version}];
  const ticket = () => ({
    id, reference, subject: "Delivery assistance", status, email_required: emailRequired,
    assigned: true, unread, satisfaction: rating, updated_at: version,
  });
  await page.route("**/api/support/ai**", route => route.fulfill({
    json: {conversation: "attached-chat", messages: [{id:"original", role:"user", content:"My delivery failed."}]},
  }));
  await page.route("**/api/support/tickets", async route => {
    const input = route.request().postDataJSON();
    expect(input.conversation).toBe("attached-chat");
    expect(input.description).toBe("Please investigate my delivery.");
    expect(input.subject).toBe("Support conversation");
    expect(input.inbox_version).toBe(1);
    expect(input).not.toHaveProperty("project_id");
    expect(input).not.toHaveProperty("email");
    await route.fulfill({status:201, json:{ticket_id:id, reference, in_app:true, status:"open"}});
  });
  await page.route("**/api/support/human?**", async route => {
    const url = new URL(route.request().url());
    if (route.request().method() === "POST") {
      const data = route.request().postDataJSON();
      if (data.action === "presence") {
        expect(data).toEqual({action:"presence"});
        expect(url.searchParams.get("ticket")).toBe(id);
        heartbeatCount++;
        await route.fulfill({status:503, json:{detail:"Activity signal unavailable"}});
        return;
      }
      if (data.action === "read") {
        expect(data.message_id).toBe("1");
        unread = false;
      } else {
        expect(data.version).toBe(version);
        if (data.action === "rate") rating = data.rating;
        else if (data.action === "reopen") {status = "open"; rating = null;}
        else {
          posted++;
          messages.push({id:"2",role:"customer",content:data.message,created_at:"2026-11-30T04:00:01Z"});
        }
        version = "2026-11-30T04:00:0" + (posted + (rating ?? 0) + 1) + "Z";
      }
      await route.fulfill({json:ticket()});
    } else if (url.searchParams.has("unread")) {
      const responseStatus = unreadStatus;
      await route.fulfill({
        status: responseStatus,
        json: responseStatus === 200 ? {
          unread_count: unread ? 1 : 0, inbox_version: 1, accepts_inbox_tickets: true,
        } : {},
      });
      if (responseStatus === 401) authLossResponses++;
    } else if (url.searchParams.has("ticket")) {
      await route.fulfill({json:{...ticket(),presence_version:presenceVersion,description:"Please investigate my delivery.",
        transcript:[{id:"original",role:"user",content:"My delivery failed.",created_at:"2026-11-30T03:59:00Z"}],
        messages, last_staff_message_id:"1", next_page:null}});
    } else await route.fulfill({json:{tickets:[ticket()],next_page:null}});
  });
  await page.goto("/support");
  await page.getByRole("button",{name:"Open Hookstride Support"}).click();
  const widget = page.getByRole("dialog", { name: "Hookstride Support" });
  await expect(widget.getByText("My delivery failed.")).toBeVisible();
  await expect(widget.getByRole("button", { name: /My support tickets/ })).toBeVisible();
  await widget.getByRole("button",{name:"Talk to a human"}).click();
  const attach = widget.getByRole("checkbox", { name: /Attach this conversation/ });
  await expect(attach).toBeChecked();
  await expect(widget.getByRole("checkbox", { name: /Also show this ticket/ })).toHaveCount(0);
  await expect(widget.getByRole("textbox", { name: /Reply email/ })).toHaveCount(0);
  const originalViewport = page.viewportSize();
  for (const width of [1366, 390]) {
    await page.setViewportSize({ width, height: 768 });
    for (const choice of [attach]) {
      const layout = await choice.evaluate((control) => {
        const checkbox = control.getBoundingClientRect();
        const label = control.closest("label")!.getBoundingClientRect();
        const caption = control.nextElementSibling!.getBoundingClientRect();
        return {
          width: checkbox.width,
          height: checkbox.height,
          tapHeight: label.height,
          nextToCaption: checkbox.right < caption.left && checkbox.top < caption.bottom && checkbox.bottom > caption.top,
        };
      });
      expect(layout).toMatchObject({ width: 18, height: 18, nextToCaption: true });
      expect(layout.tapHeight).toBeGreaterThanOrEqual(44);
    }
  }
  if (originalViewport) await page.setViewportSize(originalViewport);
  await widget.getByRole("textbox", { name: "Your message" }).fill("Please investigate my delivery.");
  await widget.getByRole("button",{name:"Send to support"}).click();
  await expect(widget.getByText(reference,{exact:true})).toBeVisible();
  await expect(widget.getByText("We are investigating your issue.")).toBeVisible();
  await expect(widget.getByText("Please investigate my delivery.", { exact: true })).toBeVisible();
  await expect.poll(() => unread).toBe(false);
  const refreshThread = widget.getByRole("button",{name:"Refresh",exact:true});
  const activityHelp = widget.getByText("Support can see when you’re active in this ticket.");
  await expect(activityHelp).toHaveCount(0);
  expect(heartbeatCount).toBe(0); // Older backend.
  presenceVersion = 1;
  await page.evaluate(() => { document.documentElement.dataset.testFocused = "no"; });
  await refreshThread.click();
  await expect(activityHelp).toBeVisible();
  expect(heartbeatCount).toBe(0);
  await page.evaluate(() => {
    document.documentElement.dataset.testFocused = "yes";
    document.documentElement.dataset.testHidden = "yes";
  });
  await page.clock.runFor(16000);
  expect(heartbeatCount).toBe(0);
  await page.evaluate(() => { document.documentElement.dataset.testHidden = "no"; });
  await refreshThread.click();
  await expect.poll(() => heartbeatCount).toBe(1);
  await refreshThread.click();
  await expect(widget.getByText(reference,{exact:true})).toBeVisible();
  await expect(widget.getByRole("alert")).toHaveCount(0);
  expect(heartbeatCount).toBe(1); // Refresh cannot bypass throttling.
  for (const width of [320, 390, 768, 1366]) {
    await page.setViewportSize({width,height:768});
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(3);
  }
  const reply = widget.getByRole("textbox", { name: "Message to your support agent" });
  await reply.fill("Thank you for checking.");
  unreadStatus = 503;
  const temporaryFailure = page.waitForResponse(
    (response) => response.url().endsWith("/api/support/human?unread=1") && response.status() === 503,
  );
  await page.clock.runFor(31000);
  await (await temporaryFailure).finished();
  await page.clock.runFor(1000);
  await expect(widget.getByText(reference, { exact: true })).toBeVisible();
  await expect(reply).toHaveValue("Thank you for checking.");
  await widget.getByRole("button",{name:"Send message",exact:true}).click();
  await expect(widget.getByText("Thank you for checking.")).toBeVisible();
  expect(posted).toBe(1);
  status = "resolved";
  await widget.getByRole("button",{name:"Refresh",exact:true}).click();
  await expect(widget.getByRole("heading",{name:"Rate your support experience"})).toBeVisible();
  await expect(activityHelp).toHaveCount(0);
  const inactiveHeartbeats = heartbeatCount;
  await page.clock.runFor(16000);
  expect(heartbeatCount).toBe(inactiveHeartbeats);
  await widget.getByRole("button",{name:"Rate 5 out of 5"}).click();
  await expect(widget.getByText("Thank you for rating support: 5/5.")).toBeVisible();
  page.once("dialog",dialog => dialog.accept());
  await widget.getByRole("button",{name:"Reopen ticket"}).click();
  await expect(widget.getByRole("textbox",{name:"Message to your support agent"})).toBeVisible();
  emailRequired = true;
  await widget.getByRole("button",{name:"Refresh",exact:true}).click();
  await expect(widget.getByRole("link",{name:"support@hookstride.com"})).toHaveAttribute("href","mailto:support@hookstride.com?subject="+reference);
  await expect(widget.getByRole("textbox",{name:"Message to your support agent"})).toHaveCount(0);
  await expect(activityHelp).toHaveCount(0);
  const emailHeartbeats = heartbeatCount;
  await page.clock.runFor(16000);
  expect(heartbeatCount).toBe(emailHeartbeats);

  unreadStatus = 401;
  // Polling schedules the next timer only after the previous network request
  // completes. A single fake-clock advance may precede that scheduling.
  await expect.poll(async () => {
    await page.clock.runFor(31000);
    return authLossResponses;
  }, { timeout: 10000, intervals: [100, 250, 500] }).toBeGreaterThan(0);
  await expect(widget.getByRole("link", { name: "support@hookstride.com" })).toHaveCount(0);
  await expect(widget.getByRole("button", { name: /My support tickets/ })).toHaveCount(0);
  await expect(widget.getByRole("button", { name: "Talk to a human" })).toBeVisible();
});

test("support ignores legacy management suggestions and offers human help", async ({page}) => {
  let writes = 0;
  await page.route("**/api/support/project-actions**", async route => {
    writes++;
    await route.fulfill({status: 500, json: {detail: "Unexpected action"}});
  });
  await page.route("**/api/support/ai**", async route => {
    if (route.request().method() === "GET") {
      await route.fulfill({json: {messages: []}});
      return;
    }
    await route.fulfill({
      contentType: "text/event-stream",
      body: 'event: start\ndata: {"conversation":"scope","references":[]}\n\n'
        + 'event: delta\ndata: {"text":"Open Destinations in your project dashboard."}\n\n'
        + 'event: action\ndata: {"kind":"destination"}\n\n'
        + 'event: done\ndata: {"id":"reply"}\n\n',
    });
  });
  await page.goto("/docs?support_project_id=00000000-0000-4000-8000-000000000001");
  await page.getByRole("button", {name: "Open Hookstride Support"}).click();
  const panel = page.getByRole("dialog", {name: "Hookstride Support"});
  await panel.getByRole("textbox", {name: "Your support question"}).fill("Create a destination");
  await panel.getByRole("button", {name: "Send question"}).click();
  await expect(panel).toContainText("Open Destinations in your project dashboard.");
  await expect(panel.getByRole("button", {name: /Project assistance|Add destination|Review destination setup/})).toHaveCount(0);
  await panel.getByRole("button", {name: "Talk to a human"}).click();
  await expect(panel.getByRole("button", {name: "Send to support"})).toBeVisible();
  expect(writes).toBe(0);
});

for (const complete of [false, true]) {
  test("support code block completion " + complete, async ({ page }) => {
    await page.route("**/api/support/ai", async (route) => {
      const answer = "```js\nconst order = 42;\n```";
      const frames =
        'event: start\ndata: {"conversation":"code","references":[]}\n\n' +
        "event: delta\ndata: " + JSON.stringify({ text: answer }) + "\n\n" +
        (complete ? 'event: done\ndata: {"id":"saved"}\n\n' : "");
      await route.fulfill({ contentType: "text/event-stream", body: frames });
    });
    await page.goto("/support");
    await page.getByRole("button", { name: "Open Hookstride Support" }).click();
    await page.getByRole("textbox", { name: "Your support question" }).fill("Show a code example");
    await page.getByRole("button", { name: "Send question" }).click();
    const copy = page.getByRole("button", { name: "Copy code" });
    if (complete) {
      await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
      await copy.click();
      await expect(page.locator(".hs-support-example [role=status]")).toHaveText("Copied");
      expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("const order = 42;");
    } else {
      await expect(page.locator(".hs-support-markdown").last()).toContainText("interrupted");
      await expect(copy).toHaveCount(0);
    }
  });
}
