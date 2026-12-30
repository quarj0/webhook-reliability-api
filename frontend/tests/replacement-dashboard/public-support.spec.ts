import { expect, test } from "@playwright/test";
import { createCipheriv, createHash, randomBytes } from "node:crypto";

if (process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE) {
  test.use({ launchOptions: { executablePath: process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE } });
}

test("public widget uses the redesigned drawer and preserves the support exchange", async ({ page }) => {
  const requests: unknown[] = [];
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === "/api/support/human") return route.fulfill({ status: 401, json: { detail: "Unauthorized" } });
    if (url.pathname === "/api/support/ai") {
      if (route.request().method() === "POST") {
        requests.push(route.request().postDataJSON());
        return route.fulfill({
          contentType: "text/event-stream",
          body: 'event: start\ndata: {"conversation":"fixture-token"}\n\nevent: delta\ndata: {"text":"Fixture diagnostics."}\n\nevent: done\ndata: {"id":"fixture-message"}\n\n',
        });
      }
      if (url.searchParams.has("history")) return route.fulfill({ json: { conversations: [] } });
      return route.fulfill({ status: 404, json: {} });
    }
    if (url.pathname.startsWith("/api/support")) return route.abort();
    return route.continue();
  });
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/");
  const trigger = page.getByRole("button", { name: "Open Hookstride Support" });
  await expect(trigger).toBeVisible();
  await expect(trigger).toHaveCSS("border-radius", "12px");
  await trigger.click();
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  await expect(dialog).toBeVisible();
  await expect(dialog).toHaveCSS("background-color", "rgb(17, 17, 20)");
  await expect(dialog).toHaveCSS("width", "420px");
  await page.emulateMedia({ colorScheme: "light" });
  await expect(dialog).toHaveCSS("background-color", "rgb(255, 255, 255)");
  await expect(dialog.getByRole("heading", { name: "Hookstride Support" })).toHaveCSS("color", "rgb(23, 37, 50)");
  await page.emulateMedia({ colorScheme: "dark" });
  await expect(dialog.getByText("Never share API keys, signing secrets or OTP codes.")).toBeVisible();
  await dialog.getByRole("button", { name: "Understand credit exhaustion" }).click();
  await expect(dialog.getByText("Fixture diagnostics.")).toBeVisible();
  expect(requests).toEqual([{ message: "Understand credit exhaustion" }]);
  await dialog.getByRole("button", { name: "Conversation history" }).click();
  await expect(dialog.getByText("No previous conversations for this project.")).toBeVisible();
  await dialog.getByRole("button", { name: "Close support" }).click();
  await expect(trigger).toBeFocused();
  await page.setViewportSize({ width: 390, height: 844 });
  await trigger.click();
  await expect(dialog).toHaveCSS("width", "350px");
  await expect(dialog).toBeVisible();
});

test("guest ticket keeps email verification and replies on the existing endpoint", async ({ page }) => {
  const ticket = "12345678-1234-1234-1234-123456789012";
  const path = "/api/support/guest/" + ticket;
  let verified = false;
  const submissions: unknown[] = [];
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === path) {
      if (route.request().method() === "POST") {
        const data = route.request().postDataJSON();
        submissions.push(data);
        if (data.action === "verify") verified = true;
        return route.fulfill({ json: {} });
      }
      if (!verified) return route.fulfill({ status: 401, json: {} });
      return route.fulfill({ json: {
        reference: "FIXTURE-1", subject: "Guest issue", status: "open",
        updated_at: "2026-12-21T00:00:00Z", description: "Fixture support request",
        can_reply: true, assigned: false, next_page: null, messages: [],
      } });
    }
    if (url.pathname.startsWith("/api/support")) return route.abort();
    return route.continue();
  });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/support/ticket?guest_ticket=" + ticket);
  await page.getByLabel("Email address").fill("fixture@example.invalid");
  await page.getByRole("button", { name: "Send verification code" }).click();
  await page.getByLabel("Verification code").fill("12345678");
  await page.getByRole("button", { name: "Open conversation" }).click();
  await expect(page.getByRole("heading", { name: "Guest issue" })).toBeVisible();
  await expect(page.locator(".hs-support-card").first()).toHaveCSS("background-color", "rgb(17, 17, 20)");
  await page.emulateMedia({ colorScheme: "light" });
  await expect(page.locator(".hs-support-card").first()).toHaveCSS("background-color", "rgb(255, 255, 255)");
  await page.getByLabel("Reply to support").fill("Fixture reply");
  await page.getByRole("button", { name: "Send reply" }).click();
  await expect.poll(() => submissions).toEqual([
    { action: "start", email: "fixture@example.invalid" },
    { action: "verify", code: "12345678" },
    { action: "reply", message: "Fixture reply", version: "2026-12-21T00:00:00Z" },
  ]);
});

test("signed-in public support opens the authorized account ticket and transcript", async ({ context, page, request }) => {
  const path = "/api/support/human?unread=1";
  const anonymous = await request.get(path);
  expect(anonymous.status()).toBe(401);
  expect(anonymous.headers()["cache-control"]).toContain("no-store");

  // Use the test server's sealed, synthetic session. Inbox data comes from the
  // loopback authenticated upstream through the real Next support route.
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const body = Buffer.concat([cipher.update(JSON.stringify({
    version: 1, token: "whrctl_fixture_not_a_real_token", expiresAt: Date.now() + 600_000,
  })), cipher.final()]);
  await context.addCookies([{
    name: "hookstride_web_session", value: Buffer.concat([iv, cipher.getAuthTag(), body]).toString("base64url"),
    url: "http://127.0.0.1:3213", httpOnly: true,
  }]);
  const supportRequests: string[] = [];
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname.startsWith("/api/support")) {
      if (url.pathname !== "/api/support/human" || route.request().method() !== "GET") return route.abort();
      supportRequests.push(url.search);
    }
    return route.continue();
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  await dialog.getByRole("button", { name: "My support tickets" }).click();
  await dialog.getByRole("button", { name: /Account delivery request/ }).click();
  await expect(dialog.getByRole("heading", { name: "Account delivery request" })).toBeVisible();
  await expect(dialog.getByText("Fixture account-owned ticket.")).toBeVisible();
  await expect(dialog.getByText("Fixture support follow-up.")).toBeVisible();
  await dialog.getByText("Original support conversation", { exact: true }).click();
  await expect(dialog.getByText("Fixture account transcript.")).toBeVisible();
  expect(supportRequests).toContain("?unread=1");
  expect(supportRequests).toContain("?page=1");
  expect(supportRequests).toContain("?ticket=c01a0000-0000-4000-8000-000000000001");
});

test("authenticated Support tables keep readable dashboard colors and scroll within mobile panel", async ({ context, page }) => {
  const site = "http://127.0.0.1:3213";
  const workspaceId = "22222222-2222-2222-2222-222222222222";
  const projectId = "11111111-1111-1111-1111-111111111111";
  const userId = "70ab5928-40d4-4d30-8f20-9f75851fc912";
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const body = Buffer.concat([cipher.update(JSON.stringify({
    version: 1, token: "whrctl_fixture_not_a_real_token", expiresAt: Date.now() + 600_000,
  })), cipher.final()]);
  await context.addCookies([{
    name: "hookstride_web_session", value: Buffer.concat([iv, cipher.getAuthTag(), body]).toString("base64url"),
    url: site, httpOnly: true,
  }]);
  const markdown = [
    "Possible causes:",
    "",
    "| Possible cause | How to confirm | Fix |",
    "| --- | --- | --- |",
    "| **Signing secret mismatch** | Check the receiver configuration. | Update the signing secret. |",
    "| Clock skew | Compare the current timestamp. | Use `date` to verify the clock. |",
    "| Wrong header | Check the actual delivery request. | Follow the documented signature format. |",
  ].join("\n");
  await page.route("**/*", async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === "/api/dashboard/delivery-stream") return route.fulfill({ status: 204 });
    if (url.pathname === "/api/dashboard/live") {
      const section = url.searchParams.get("section");
      if (section === "destinations") return route.fulfill({ json: { results: [], count: 0, hasNext: false, capabilities: {} } });
      if (section === "logs") return route.fulfill({ json: { results: [], count: 0, hasNext: false } });
      if (section) return route.fulfill({ json: { usage: { allowance: { effective_plan: "team", events_remaining: 37 } }, metrics: null } });
      return route.fulfill({ json: {
        user: { id: userId, public_id: userId, email: "fixture@example.invalid", first_name: "Fixture", last_name: "User" },
        memberships: [{ account_id: workspaceId, account_name: "Fixture Workspace", role: "owner" }],
        projects: [{ id: projectId, account_id: workspaceId, account_name: "Fixture Workspace", name: "Backend Project", slug: "backend-project", environment: "production", role: "owner", is_active: true }],
      } });
    }
    if (url.pathname === "/api/support/ai") {
      if (request.method() === "POST") {
        expect(request.postDataJSON().project_id).toBe(projectId);
        return route.fulfill({ contentType: "text/event-stream", body:
          'event: start\ndata: {"conversation":"fixture-table"}\n\nevent: delta\ndata: ' +
          JSON.stringify({ text: markdown }) + '\n\nevent: done\ndata: {"id":"fixture-message"}\n\n' });
      }
      return route.fulfill({ json: { conversations: [] } });
    }
    if (url.pathname === "/api/support/announcements") return route.fulfill({ json: { announcements: [] } });
    if (url.pathname.startsWith("/api/support")) return route.fulfill({ status: 404, json: {} });
    return route.continue();
  });

  await page.setViewportSize({ width: 1366, height: 768 });
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/dashboard?mode=production&section=support");
  await expect(page.getByRole("heading", { name: "HookStride AI Diagnostics Assistant" })).toBeVisible();
  await page.getByPlaceholder("Ask about delivery errors, auto-replay policies, HMAC verification...").fill("Why did my event fail?");
  await page.getByRole("button", { name: "Ask AI", exact: true }).click();
  const answer = page.locator(".hs-dashboard-support-answer");
  const table = answer.locator(".hs-support-table");
  const scroll = answer.locator(".hs-support-table-scroll");
  await expect(table.getByRole("columnheader", { name: "Possible cause" })).toBeVisible();
  await expect(table.locator("tbody tr")).toHaveCount(3);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await expect(table.locator("th").first()).toHaveCSS("background-color", "rgb(24, 24, 27)");
    await expect(table.locator("th").first()).toHaveCSS("color", "rgb(228, 228, 231)");
    await expect(table.locator("tbody tr").nth(0).locator("td").first()).toHaveCSS("background-color", "rgb(9, 9, 11)");
    await expect(table.locator("tbody tr").nth(1).locator("td").first()).toHaveCSS("background-color", "rgb(17, 17, 19)");
    await expect(table.locator("tbody tr").nth(1).locator("td").first()).toHaveCSS("color", "rgb(212, 212, 216)");
    await expect(table.locator("code")).toHaveCSS("background-color", "rgb(39, 39, 42)");
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(scroll).toHaveCSS("overflow-x", "auto");
  await expect.poll(async () => {
    const bounds = await scroll.boundingBox();
    return bounds !== null && bounds.x >= 0 && bounds.x + bounds.width <= 390;
  }).toBe(true);
  await expect.poll(() => scroll.evaluate(el => el.scrollWidth > el.clientWidth)).toBe(true);
});
