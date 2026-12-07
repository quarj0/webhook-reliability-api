import { expect, test } from "@playwright/test";

const ticket = "62cdeb5a-e183-41ea-97ef-50ea1283aa5b";
const endpoint = "/api/support/guest/" + ticket;
const portal = "/support/ticket?guest_ticket=" + ticket;

test("guest reopens a conversation, recovers a rejected code and replies", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 });
  let authorized = false;
  let replied = false;
  await page.route("**" + endpoint, async (route) => {
    const request = route.request();
    if (request.method() === "GET") {
      return authorized ? route.fulfill({ json: {
        reference: "HS-TEST", subject: "Help with a webhook", status: "open",
        updated_at: "2026-12-01T11:15:00Z", description: "Please check my event.",
        can_reply: true, assigned: false, next_page: null,
        messages: [{ id: "one", role: "human", content: "Can you share the event ID?", created_at: "2026-12-01T11:15:00Z" },
          ...(replied ? [{ id: "two", role: "customer", content: "Event ID: test-42", created_at: "2026-12-01T11:15:01Z" }] : [])],
      } }) : route.fulfill({ status: 401, json: { detail: "Verify your email" } });
    }
    const data = request.postDataJSON();
    if (data.action === "start") {
      expect(data).toEqual({ action: "start", email: "guest@example.com" });
      return route.fulfill({ status: 202, json: { ok: true } });
    }
    if (data.action === "verify" && data.code !== "01234567") {
      return route.fulfill({ status: 400, json: { detail: "The code is invalid or expired." } });
    }
    if (data.action === "verify") authorized = true;
    if (data.action === "reply") {
      expect(data).toEqual({ action: "reply", message: "Event ID: test-42", version: "2026-12-01T11:15:00Z" });
      replied = true;
    }
    if (data.action === "forget") authorized = false;
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto(portal);
  await expect(page.getByText("Can you share the event ID?")).toHaveCount(0);
  await page.getByLabel("Email address").fill("guest@example.com");
  await page.getByRole("button", { name: "Send verification code" }).click();
  await page.getByLabel("Verification code").fill("11111111");
  await page.getByRole("button", { name: "Open conversation" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "The code is invalid or expired." })).toContainText("invalid or expired");
  await page.getByLabel("Verification code").fill("01234567");
  await page.getByRole("button", { name: "Open conversation" }).click();
  await expect(page.getByText("Support agent", { exact: true })).toBeVisible();
  await page.getByLabel("Reply to support").fill("Event ID: test-42");
  await page.getByRole("button", { name: "Send reply" }).click();
  await expect(page.getByText("Event ID: test-42")).toBeVisible();
  await page.reload();
  await expect(page.getByText("Event ID: test-42")).toBeVisible();
  await expect(page).toHaveURL(new RegExp("guest_ticket=" + ticket + "$"));
  await page.getByRole("button", { name: "Lock conversation on this browser" }).click();
  await expect(page.getByLabel("Email address")).toBeVisible();
  await expect(page.getByText("Can you share the event ID?")).toHaveCount(0);
});

test("server relay rejects cross-origin writes and anonymous private reads", async ({ request }) => {
  const cross = await request.post(endpoint, {
    headers: { origin: "https://foreign.invalid", "sec-fetch-site": "cross-site" },
    data: { action: "start", email: "guest@example.com" },
  });
  expect(cross.status()).toBe(403);
  const anonymous = await request.get(endpoint);
  expect(anonymous.status()).toBe(401);
  expect(anonymous.headers()["cache-control"]).toContain("no-store");
  const cookie = anonymous.headers()["set-cookie"] ?? "";
  expect(cookie).toContain("HttpOnly");
  expect(cookie).toContain("Secure");
  expect(cookie).toContain("SameSite=strict");
  expect(cookie).toContain("Path=" + endpoint);
});

test("message-first guest composer links only a returned guest conversation", async ({ page }) => {
  let payload: Record<string, unknown> | undefined;
  await page.route("**/api/support/human?unread=1", (route) =>
    route.fulfill({ status: 401, json: { detail: "Sign in to see your inbox" } }),
  );
  await page.route("**/api/support/tickets", async (route) => {
    payload = route.request().postDataJSON();
    await route.fulfill({ status: 201, json: { reference: "HS-TEST", guest_ticket_id: ticket } });
  });
  await page.goto("/support");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await page.getByRole("button", { name: "Talk to a human" }).click();
  await page.getByRole("textbox", { name: /Reply email/ }).fill("guest@example.com");
  await page.getByRole("textbox", { name: "Your message" }).fill("Delivery stopped in the test workspace.");
  await page.getByRole("button", { name: "Send to support" }).click();
  await expect(page.getByRole("link", { name: "Verify your email to follow the conversation" }))
    .toHaveAttribute("href", portal);
  expect(payload).toMatchObject({
    email: "guest@example.com", guest_portal: true, category: "other",
    subject: "Support conversation", description: "Delivery stopped in the test workspace.",
  });
  expect(payload).not.toHaveProperty("inbox_version");
});
