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

test("public support greeting waits for cookie acknowledgement and appears once per session", async ({ page }) => {
  await page.clock.install();
  await page.goto("/");
  const launcher = page.getByRole("button", { name: "Open Hookstride Support" });
  await expect(launcher).toBeVisible();
  await page.clock.runFor(16000);
  const notice = page.getByRole("complementary", { name: "Cookie information" });
  await expect(notice).toBeVisible();
  await expect(page.getByText("Do you need help?")).toBeHidden();
  await notice.getByRole("button", { name: "Got it" }).click();
  await expect(notice).toHaveCount(0);
  // Allow a full greeting interval after acknowledgement even if the widget
  // hydrated later than the cookie notice on a slower mobile browser.
  await page.clock.runFor(16000);
  await expect(page.getByText("Do you need help?")).toBeVisible();
  await expect(page.getByText("Hi! I'm your Hookstride assistant.")).toBeVisible();
  await expect(page.getByRole("dialog", { name: "Hookstride Support" })).toHaveCount(0);
  await page.getByRole("button", { name: "Do you need help?" }).click();
  await expect(page.getByRole("dialog", { name: "Hookstride Support" })).toBeVisible();
  await expect(page.getByText("Do you need help?")).toHaveCount(0);
  for (const path of ["/docs", "/integrations", "/"]) {
    await page.goto(path);
    await page.clock.runFor(16000);
    await expect(page.getByText("Do you need help?")).toHaveCount(0);
    await expect(launcher).toBeVisible();
  }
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

test("destination creation needs a separate form and explicit confirmation", async ({
  page,
}) => {
  const projectId = "11111111-1111-4111-8111-111111111111";
  const posted: Array<{ name: string; url: string }> = [];
  await page.route(
    "**/api/projects/" + projectId + "/destinations",
    async (route) => {
      const request = route.request();
      expect(request.method()).toBe("POST");
      const data = request.postDataJSON() as { name: string; url: string };
      posted.push(data);
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          destination: { id: "22222222-2222-4222-8222-222222222222", ...data },
          signing_secret: "one-time-test-secret-value",
        }),
      });
    },
  );
  await page.goto("/docs?support_project_id=" + projectId);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("button", { name: /Add destination/ }).click();
  await expect(
    page
      .getByRole("dialog", { name: "Hookstride Support" })
      .getByRole("heading", { name: "Add a destination" }),
  ).toBeVisible();
  await page.getByRole("textbox", { name: "Name" }).fill("My app");
  await page
    .getByRole("textbox", { name: "HTTPS receiver URL" })
    .fill("https://example.com/hooks");
  await page.getByRole("button", { name: "Review destination" }).click();
  await expect(
    page.getByRole("heading", { name: "Confirm destination" }),
  ).toBeVisible();
  expect(posted).toHaveLength(0);
  await page.getByRole("button", { name: "Confirm & create" }).click();
  await expect(
    page.getByRole("heading", { name: "Destination created" }),
  ).toBeVisible();
  expect(posted).toEqual([
    { name: "My app", url: "https://example.com/hooks" },
  ]);
  const credentialDialog = page.getByRole("dialog", {
    name: "Save your signing secret",
  });
  await expect(credentialDialog).toBeVisible();
  await expect(credentialDialog.locator(".hs-secret-dialog-value")).toHaveText(
    "one-time-test-secret-value",
  );
  await page.keyboard.press("Escape");
  await expect(credentialDialog).toBeVisible();
  await page.mouse.click(10, 10);
  await expect(credentialDialog).toBeVisible();
  await expect(
    page.getByRole("dialog", { name: "Hookstride Support" }),
  ).toBeVisible();
  await expect(page.locator(".hs-support-messages")).toHaveCount(0);
  await credentialDialog.getByRole("button", { name: "Done" }).click();
  await expect(credentialDialog).toHaveCount(0);
  await page.getByRole("button", { name: /Back to conversation/ }).click();
  await expect(page.getByText("one-time-test-secret-value")).toHaveCount(0);
});

test("support cannot create a destination when the server refuses the user's role", async ({
  page,
}) => {
  const projectId = "11111111-1111-4111-8111-111111111111";
  await page.route(
    "**/api/projects/" + projectId + "/destinations",
    async (route) => {
      await route.fulfill({
        status: 403,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Forbidden." }),
      });
    },
  );
  await page.goto("/docs?support_project_id=" + projectId);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("button", { name: /Add destination/ }).click();
  await page.getByRole("textbox", { name: "Name" }).fill("Receiver");
  await page
    .getByRole("textbox", { name: "HTTPS receiver URL" })
    .fill("https://example.com/hooks");
  await page.getByRole("button", { name: "Review destination" }).click();
  await page.getByRole("button", { name: "Confirm & create" }).click();
  await expect(
    page.getByText("Your project role cannot create destinations."),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Destination created" }),
  ).toHaveCount(0);
});

test("support previews and confirms an incoming connection without putting secrets into chat", async ({
  page,
}) => {
  const projectId = "00000000-0000-4000-8000-000000000001";
  let previewCalls = 0;
  let confirmCalls = 0;
  await page.route("**/api/support/project-actions?*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        sources: [],
        routes: [],
        destinations: [],
        activity: [],
      }),
    });
  });
  await page.route("**/api/support/project-actions/preview", async (route) => {
    const payload = route.request().postDataJSON() as {
      project_id: string;
      action: string;
      payload: Record<string, unknown>;
    };
    expect(payload.project_id).toBe(projectId);
    expect(payload.action).toBe("source.create");
    expect(payload.payload.name).toBe("My incoming app");
    previewCalls++;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        approval_id: "00000000-0000-4000-8000-000000000004",
        preview: {
          name: "My incoming app",
          provider: "custom",
          credential_included: false,
        },
      }),
    });
  });
  await page.route("**/api/support/project-actions/confirm", async (route) => {
    const payload = route.request().postDataJSON() as {
      project_id: string;
      approval_id: string;
      action: string;
    };
    expect(payload.project_id).toBe(projectId);
    expect(payload.approval_id).toBe("00000000-0000-4000-8000-000000000004");
    expect(payload.action).toBe("source.create");
    confirmCalls++;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        success: true,
        result: { id: "new-source", one_time_secret: "one-time-credential" },
      }),
    });
  });
  await page.goto("/docs?support_project_id=" + projectId);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page
    .getByRole("button", {
      name: "Project assistance",
    })
    .click();
  await expect(
    page.getByRole("heading", { name: "Project assistance" }),
  ).toBeVisible();
  await page
    .getByRole("textbox", { name: "Connection name" })
    .fill("My incoming app");
  await page.getByRole("button", { name: "Review action" }).click();
  await expect(
    page.getByRole("region", { name: "Review project change" }),
  ).toBeVisible();
  expect(previewCalls).toBe(1);
  expect(confirmCalls).toBe(0);
  await page.getByRole("button", { name: "Confirm and apply" }).click();
  const credentialDialog = page.getByRole("dialog", {
    name: "Save your signing secret",
  });
  await expect(credentialDialog).toBeVisible();
  await expect(credentialDialog.locator(".hs-secret-dialog-value")).toHaveText(
    "one-time-credential",
  );
  expect(confirmCalls).toBe(1);
  await expect(page.locator(".hs-support-messages")).toHaveCount(0);
  await credentialDialog.getByRole("button", { name: "Done" }).click();
  await expect(page.getByText("one-time-credential")).toHaveCount(0);
});

test("support does not expose account controls before backend actions are deployed", async ({
  page,
}) => {
  const projectId = "00000000-0000-4000-8000-000000000001";
  await page.route("**/api/support/project-actions?*", async (route) => {
    await route.fulfill({
      status: 404,
      contentType: "application/json",
      body: JSON.stringify({ detail: "Not found." }),
    });
  });
  await page.goto("/docs?support_project_id=" + projectId);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page
    .getByRole("button", {
      name: "Project assistance",
    })
    .click();
  await expect(
    page.getByText(
      "Project assistance isn't available on this environment yet.",
    ),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Project assistance" }),
  ).toHaveCount(0);
});

test("a chat suggestion opens destination review but never creates it by itself", async ({
  page,
}) => {
  const projectId = "11111111-1111-4111-8111-111111111111";
  let writes = 0;
  await page.route(
    "**/api/projects/" + projectId + "/destinations",
    async (route) => {
      writes++;
      await route.fulfill({ status: 500, body: "Unexpected write" });
    },
  );
  await page.route("**/api/support/ai", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body:
        'event: start\ndata: {"conversation":"safe-action","references":[]}\n\n' +
        'event: action\ndata: {"kind":"destination"}\n\n' +
        'event: delta\ndata: {"text":"I can prepare the destination for your review."}\n\n' +
        'event: done\ndata: {"id":"00000000-0000-0000-0000-000000000031"}\n\n',
    });
  });
  await page.goto("/docs?support_project_id=" + projectId);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page
    .getByRole("textbox", { name: "Your support question" })
    .fill("Can you add a destination for me?");
  await page.getByRole("button", { name: "Send question" }).click();
  await expect(
    page.getByText("I can prepare the destination for your review."),
  ).toBeVisible();
  expect(writes).toBe(0);
  await page.getByRole("button", { name: "Review destination setup" }).click();
  await expect(
    page
      .getByRole("dialog", { name: "Hookstride Support" })
      .getByRole("heading", { name: "Add a destination" }),
  ).toBeVisible();
  expect(writes).toBe(0);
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

test("support connection preview includes an authorized default destination", async ({
  page,
}) => {
  const projectId = "00000000-0000-4000-8000-000000000001";
  const destinationId = "00000000-0000-4000-8000-000000000002";
  let previewCalls = 0;
  let confirmCalls = 0;
  await page.route("**/api/support/project-actions?*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        sources: [],
        routes: [],
        destinations: [
          { id: destinationId, name: "Receiver", is_active: true },
        ],
        activity: [],
      }),
    });
  });
  await page.route("**/api/support/project-actions/preview", async (route) => {
    const payload = route.request().postDataJSON() as {
      action: string;
      payload: { default_destination?: string };
    };
    expect(payload.action).toBe("source.create");
    expect(payload.payload.default_destination).toBe(destinationId);
    previewCalls++;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        approval_id: "00000000-0000-4000-8000-000000000004",
        preview: {
          name: "Incoming",
          default_destination: destinationId,
          default_destination_name: "Receiver",
        },
      }),
    });
  });
  await page.route("**/api/support/project-actions/confirm", async (route) => {
    confirmCalls++;
    await route.fulfill({ status: 500, body: "Unexpected confirmation" });
  });
  await page.goto("/docs?support_project_id=" + projectId);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page
    .getByRole("button", {
      name: "Project assistance",
    })
    .click();
  await page.getByRole("textbox", { name: "Connection name" }).fill("Incoming");
  await expect(
    page.getByRole("combobox", { name: /Default destination/ }),
  ).toHaveValue(destinationId);
  await page.getByRole("button", { name: "Review action" }).click();
  await expect(
    page.getByRole("region", { name: "Review project change" }),
  ).toContainText("Receiver");
  expect(previewCalls).toBe(1);
  expect(confirmCalls).toBe(0);
});

test("receiving endpoint edit proposes .net with review and explicit confirmation", async ({
  page,
}) => {
  const projectId = "00000000-0000-4000-8000-000000000041";
  const destinationId = "00000000-0000-4000-8000-000000000042";
  let previewCalls = 0;
  let confirmed = 0;
  await page.route("**/api/support/ai", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body:
        'event: start\ndata: {"conversation":"edit-endpoint","references":[]}\n\n' +
        'event: action\ndata: {"kind":"destination_edit"}\n\n' +
        'event: delta\ndata: {"text":"I can help edit the receiving endpoint after approval."}\n\n' +
        'event: done\ndata: {"id":"00000000-0000-0000-0000-000000000043"}\n\n',
    });
  });
  await page.route("**/api/support/project-actions?*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        sources: [],
        routes: [],
        activity: [],
        destinations: [
          {
            id: destinationId,
            name: "App receiver",
            is_active: true,
            url: "https://api.example.com/hookstride/receive?source=app",
          },
        ],
      }),
    });
  });
  await page.route("**/api/support/project-actions/preview", async (route) => {
    const body = route.request().postDataJSON() as {
      action: string;
      payload: { destination_id: string; url: string; expected_url: string };
    };
    expect(body.action).toBe("destination.update");
    expect(body.payload.destination_id).toBe(destinationId);
    expect(body.payload.expected_url).toBe(
      "https://api.example.com/hookstride/receive?source=app",
    );
    expect(body.payload.url).toBe(
      "https://api.example.net/hookstride/receive?source=app",
    );
    previewCalls++;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        approval_id: "00000000-0000-4000-8000-000000000044",
        preview: {
          current_url: body.payload.expected_url,
          new_url: body.payload.url,
        },
      }),
    });
  });
  await page.route("**/api/support/project-actions/confirm", async (route) => {
    confirmed++;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ success: true, result: { id: destinationId } }),
    });
  });
  await page.goto("/docs?support_project_id=" + projectId);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page
    .getByRole("textbox", { name: "Your support question" })
    .fill("edit my receiving endpoint tp use .net insted of .com");
  await page.getByRole("button", { name: "Send question" }).click();
  await page.getByRole("button", { name: "Edit receiving endpoint" }).click();
  await expect(
    page.getByRole("heading", { name: "Project assistance" }),
  ).toBeVisible();
  await page
    .getByRole("combobox", { name: "Receiving destination" })
    .selectOption(destinationId);
  await expect(
    page.getByRole("textbox", { name: "HTTPS receiver URL" }),
  ).toHaveValue("https://api.example.net/hookstride/receive?source=app");
  expect(confirmed).toBe(0);
  await page.getByRole("button", { name: "Review action" }).click();
  await expect(
    page.getByRole("region", { name: "Review project change" }),
  ).toContainText("api.example.net");
  expect(previewCalls).toBe(1);
  expect(confirmed).toBe(0);
  await page.getByRole("button", { name: "Confirm and apply" }).click();
  await expect(
    page.getByText("Action completed.", { exact: true }),
  ).toBeVisible();
  expect(confirmed).toBe(1);
});

test("connection and route edit offer review-only controls and no secret rotation", async ({
  page,
}) => {
  const projectId = "00000000-0000-4000-8000-000000000051";
  const sourceId = "00000000-0000-4000-8000-000000000052";
  const destinationId = "00000000-0000-4000-8000-000000000053";
  const routeId = "00000000-0000-4000-8000-000000000054";
  let confirmationCalls = 0;
  await page.route("**/api/support/project-actions?*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        sources: [
          {
            id: sourceId,
            name: "My incoming",
            routing: "rules",
            reference_path: "",
            provider: "custom",
            is_active: true,
          },
        ],
        destinations: [
          {
            id: destinationId,
            name: "App",
            url: "https://app.example.org/hook",
            is_active: true,
          },
        ],
        routes: [
          {
            id: routeId,
            source: sourceId,
            endpoint: destinationId,
            event_pattern: "*",
            match_path: "",
            match_value: "",
            is_active: true,
          },
        ],
        activity: [],
      }),
    });
  });
  await page.route("**/api/support/project-actions/preview", async (route) => {
    const data = route.request().postDataJSON() as {
      action: string;
      payload: Record<string, unknown>;
    };
    expect(data.action).toBe("route.update");
    expect(data.payload.route_id).toBe(routeId);
    expect(data.payload.event_pattern).toBe("billing.*");
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        approval_id: "00000000-0000-4000-8000-000000000055",
        preview: { route_id: routeId, new_event_pattern: "billing.*" },
      }),
    });
  });
  await page.route("**/api/support/project-actions/confirm", async (route) => {
    confirmationCalls++;
    await route.fulfill({
      status: 500,
      body: "Must not confirm automatically",
    });
  });
  await page.goto("/docs?support_project_id=" + projectId);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("button", { name: "Project assistance" }).click();
  const actions = page.getByRole("combobox", { name: "Choose an action" });
  await expect(actions).not.toContainText("MFA");
  await expect(actions).not.toContainText("API key");
  await expect(actions).not.toContainText("Billing");
  await actions.selectOption("route.update");
  const selectedRoute = page.getByRole("combobox", { name: "Event route" });
  const eventPattern = page.getByRole("textbox", { name: "Event pattern" });
  await selectedRoute.selectOption(routeId);
  await eventPattern.fill("billing.*");
  // Refresh invalidates an unfinished edit instead of pairing its stale
  // values with a newer destination/route snapshot.
  await page.getByRole("button", { name: "Refresh" }).click();
  await expect(selectedRoute).toHaveValue("");
  await selectedRoute.selectOption(routeId);
  await eventPattern.fill("billing.*");
  await page.getByRole("button", { name: "Review action" }).click();
  await expect(
    page.getByRole("region", { name: "Review project change" }),
  ).toContainText("billing.*");
  expect(confirmationCalls).toBe(0);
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

test("support remains open until an in-flight destination secret is acknowledged", async ({
  page,
}) => {
  // This multi-step race test must complete under the shared runner's CPU limit.
  test.setTimeout(60_000);
  const projectId = "11111111-1111-4111-8111-111111111111";
  let release: (() => void) | undefined;
  await page.route(
    "**/api/projects/" + projectId + "/destinations",
    async (route) => {
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          destination: {
            id: "22222222-2222-4222-8222-222222222222",
            name: "Pending",
            url: "https://example.com/hooks",
          },
          signing_secret: "secret-that-must-be-copied",
        }),
      });
    },
  );

  await page.goto("/docs?support_project_id=" + projectId);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("button", { name: /Add destination/ }).click();
  await page.getByRole("textbox", { name: "Name" }).fill("Pending");
  await page
    .getByRole("textbox", { name: "HTTPS receiver URL" })
    .fill("https://example.com/hooks");
  await page.getByRole("button", { name: "Review destination" }).click();
  await page.getByRole("button", { name: "Confirm & create" }).click();
  await expect.poll(() => Boolean(release)).toBe(true);

  await page.mouse.click(10, 10);
  await page.keyboard.press("Escape");
  await expect(
    page.getByRole("dialog", { name: "Hookstride Support" }),
  ).toBeVisible();
  release?.();

  const dialog = page.getByRole("dialog", { name: "Save your signing secret" });
  await expect(dialog).toBeVisible();
  await expect(dialog.locator(".hs-secret-dialog-value")).toHaveText(
    "secret-that-must-be-copied",
  );
  await dialog.getByRole("button", { name: "Done" }).click();
  await page.mouse.click(10, 10);
  await expect(
    page.getByRole("dialog", { name: "Hookstride Support" }),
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
      hasText: "Could not verify your saved project.",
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

test("pending delivery credential survives client-side project navigation", async ({
  page,
}) => {
  const id = "11111111-1111-4111-8111-111111111111";
  let release: (() => void) | undefined;
  await page.route("**/api/projects/" + id + "/destinations", async (route) => {
    await new Promise<void>((resolve) => {
      release = resolve;
    });
    await route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify({
        destination: {
          id: "22222222-2222-4222-8222-222222222222",
          name: "Navigation test",
          url: "https://example.com/hooks",
        },
        signing_secret: "navigation-test-one-time-secret",
      }),
    });
  });
  await page.goto("/docs?support_project_id=" + id);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("button", { name: /Add destination/ }).click();
  await page.getByRole("textbox", { name: "Name" }).fill("Navigation test");
  await page
    .getByRole("textbox", { name: "HTTPS receiver URL" })
    .fill("https://example.com/hooks");
  await page.getByRole("button", { name: "Review destination" }).click();
  await page.getByRole("button", { name: "Confirm & create" }).click();
  await expect.poll(() => Boolean(release)).toBe(true);
  // App Router observes native same-site history navigation.
  await page.evaluate(() => window.history.pushState(null, "", "/support"));
  await expect
    .poll(() => page.locator(".hs-support").getAttribute("data-scope"))
    .toBe("public");
  await expect(
    page.getByRole("heading", { name: "Confirm destination" }),
  ).toBeVisible();
  release?.();
  const dialog = page.getByRole("dialog", { name: "Save your signing secret" });
  await expect(dialog).toBeVisible();
  await expect(dialog.locator(".hs-secret-dialog-value")).toHaveText(
    "navigation-test-one-time-secret",
  );
  await dialog.getByRole("button", { name: "Done" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Confirm destination" }),
  ).toHaveCount(0);
  await page.mouse.click(10, 10);
  await expect(
    page.getByRole("dialog", { name: "Hookstride Support" }),
  ).toHaveCount(0);
});

test("human support opens without waiting for saved project validation", async ({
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

test("a late project-action lookup cannot reopen a prior project's controls", async ({
  page,
}) => {
  const firstProject = "11111111-1111-4111-8111-111111111111";
  let releaseLookup: (() => void) | undefined;
  await page.route("**/api/support/project-actions?*", async (route) => {
    await new Promise<void>((resolve) => {
      releaseLookup = resolve;
    });
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        sources: [],
        destinations: [],
        routes: [],
        activity: [],
      }),
    });
  });
  await page.goto("/docs?support_project_id=" + firstProject);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("button", { name: "Project assistance" }).click();
  await expect.poll(() => Boolean(releaseLookup)).toBe(true);
  // A project-changing navigation must invalidate the pending project-A lookup.
  await page.evaluate(() => window.history.pushState(null, "", "/support"));
  await expect(page.locator(".hs-support")).toHaveAttribute(
    "data-scope",
    "public",
  );
  releaseLookup?.();
  await expect(
    page.getByRole("heading", { name: "Project assistance" }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Choose a project", exact: true }),
  ).toHaveCount(0);
});

test("a stale project lookup cannot discard a pending destination credential", async ({
  page,
}) => {
  // This multi-step race test must complete under the shared runner's CPU limit.
  test.setTimeout(60_000);
  const projectId = "11111111-1111-4111-8111-111111111111";
  let releaseLookup: (() => void) | undefined;
  let releaseCreation: (() => void) | undefined;
  await page.route("**/api/support/project-actions?*", async (route) => {
    await new Promise<void>((resolve) => {
      releaseLookup = resolve;
    });
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        sources: [],
        routes: [],
        destinations: [],
        activity: [],
      }),
    });
  });
  await page.route(
    "**/api/projects/" + projectId + "/destinations",
    async (route) => {
      await new Promise<void>((resolve) => {
        releaseCreation = resolve;
      });
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          destination: {
            id: "22222222-2222-4222-8222-222222222222",
            name: "Safe receiver",
            url: "https://example.com/receive",
          },
          signing_secret: "credential-after-slow-lookup",
        }),
      });
    },
  );
  await page.goto("/docs?support_project_id=" + projectId);
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("button", { name: "Project assistance" }).click();
  await expect.poll(() => Boolean(releaseLookup)).toBe(true);
  await page.getByRole("button", { name: /Add destination/ }).click();
  await page.getByRole("textbox", { name: "Name" }).fill("Safe receiver");
  await page
    .getByRole("textbox", { name: "HTTPS receiver URL" })
    .fill("https://example.com/receive");
  await page.getByRole("button", { name: "Review destination" }).click();
  await page.getByRole("button", { name: "Confirm & create" }).click();
  await expect.poll(() => Boolean(releaseCreation)).toBe(true);
  releaseLookup?.();
  await expect(
    page.getByRole("heading", { name: "Confirm destination" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Project assistance" }),
  ).toHaveCount(0);
  releaseCreation?.();
  const modal = page.getByRole("dialog", { name: "Save your signing secret" });
  await expect(modal).toBeVisible();
  await expect(modal.locator(".hs-secret-dialog-value")).toHaveText(
    "credential-after-slow-lookup",
  );
  await modal.getByRole("button", { name: "Done" }).click();
  await expect(modal).toHaveCount(0);
  await page.mouse.click(10, 10);
  await expect(
    page.getByRole("dialog", { name: "Hookstride Support" }),
  ).toHaveCount(0);
});


test("human support thread keeps ticket reference, replies, reopening and email escalation connected", async ({ page }) => {
  const id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const reference = "HS-AAAAAAAAAAAA";
  let status = "open";
  let emailRequired = false;
  let rating: number | null = null;
  let version = "2026-11-30T04:00:00Z";
  let unread = true;
  let posted = 0;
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
    expect(input).not.toHaveProperty("project_id");
    expect(input).not.toHaveProperty("email");
    await route.fulfill({status:201, json:{ticket_id:id, reference, in_app:true, status:"open"}});
  });
  await page.route("**/api/support/human?**", async route => {
    const url = new URL(route.request().url());
    if (route.request().method() === "POST") {
      const data = route.request().postDataJSON();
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
      await route.fulfill({json:{unread_count:unread ? 1 : 0}});
    } else if (url.searchParams.has("ticket")) {
      await route.fulfill({json:{...ticket(),description:"Please investigate my delivery.",
        transcript:[{id:"original",role:"user",content:"My delivery failed.",created_at:"2026-11-30T03:59:00Z"}],
        messages, last_staff_message_id:"1", next_page:null}});
    } else await route.fulfill({json:{tickets:[ticket()],next_page:null}});
  });
  await page.goto("/support");
  await page.getByRole("button",{name:"Open Hookstride Support"}).click();
  const widget = page.getByRole("dialog", { name: "Hookstride Support" });
  await expect(widget.getByText("My delivery failed.")).toBeVisible();
  await widget.getByRole("button",{name:"Talk to a human"}).click();
  await expect(widget.getByRole("checkbox",{name:/Attach this conversation/})).toBeChecked();
  await widget.getByRole("textbox", { name: "Your message" }).fill("Please investigate my delivery.");
  await expect(widget.getByRole("button",{name:"Send to support"})).toBeVisible();
  await expect(widget.getByRole("textbox",{name:/Reply email/})).toHaveCount(0);
  await widget.getByRole("button",{name:"Send to support"}).click();
  await expect(widget.getByText(reference,{exact:true})).toBeVisible();
  await expect(widget.getByText("We are investigating your issue.")).toBeVisible();
  await expect(widget.getByText("Please investigate my delivery.", { exact: true })).toBeVisible();
  await expect.poll(() => unread).toBe(false);
  for (const width of [320, 390, 768, 1366]) {
    await page.setViewportSize({width,height:768});
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(3);
  }
  await widget.getByRole("textbox",{name:"Message to your support agent"}).fill("Thank you for checking.");
  await widget.getByRole("button",{name:"Send message",exact:true}).click();
  await expect(widget.getByText("Thank you for checking.")).toBeVisible();
  expect(posted).toBe(1);
  status = "resolved";
  await widget.getByRole("button",{name:"Refresh",exact:true}).click();
  await widget.getByRole("button",{name:"Rate 5 out of 5"}).click();
  await expect(widget.getByText("Thank you for rating support: 5/5.")).toBeVisible();
  page.once("dialog",dialog => dialog.accept());
  await widget.getByRole("button",{name:"Reopen ticket"}).click();
  await expect(widget.getByRole("textbox",{name:"Message to your support agent"})).toBeVisible();
  emailRequired = true;
  await widget.getByRole("button",{name:"Refresh",exact:true}).click();
  await expect(widget.getByRole("link",{name:"support@hookstride.com"})).toHaveAttribute("href","mailto:support@hookstride.com?subject="+reference);
  await expect(widget.getByRole("textbox",{name:"Message to your support agent"})).toHaveCount(0);
});


test("support is an unobtrusive fixed circular launcher with an expandable responsive panel", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("/support");
  const launcher = page.getByRole("button", { name: "Open Hookstride Support" });
  await expect(launcher).toBeVisible();
  const bounds = await launcher.boundingBox();
  expect(bounds).not.toBeNull();
  expect(bounds!.width).toBe(bounds!.height);
  expect(1366 - bounds!.x - bounds!.width).toBeLessThanOrEqual(24);
  expect(768 - bounds!.y - bounds!.height).toBeLessThanOrEqual(24);
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  expect(await launcher.boundingBox()).toEqual(bounds);
  await launcher.click();
  const panel = page.getByRole("dialog", { name: "Hookstride Support" });
  await expect(panel).toBeVisible();
  await expect(panel.getByRole("button", { name: "How do I get started?" })).toBeVisible();
  const compact = await panel.boundingBox();
  await panel.getByRole("button", { name: "Expand support" }).click();
  await expect(panel).toHaveAttribute("data-expanded", "true");
  expect((await panel.boundingBox())!.width).toBeGreaterThan(compact!.width);
  await panel.getByRole("button", { name: "Restore support size" }).click();
  await expect(panel).toHaveAttribute("data-expanded", "false");
  for (const width of [320, 390, 768, 1366]) {
    await page.setViewportSize({ width, height: 648 });
    const box = (await panel.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(width);
    expect(box.y).toBeGreaterThanOrEqual(0);
    expect(box.y + box.height).toBeLessThanOrEqual(648);
  }
  await panel.getByRole("button", { name: "Close support" }).click();
  await expect(panel).toHaveCount(0);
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
