import { expect, test } from "@playwright/test";
import { explicitHumanRequest, extractHandoffContext, handoffHref, handoffTopic, HUMAN_HANDOFF_MESSAGE } from "../../src/lib/support-handoff";

if (process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE) {
  test.use({ launchOptions: { executablePath: process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE } });
}

const incident = [
  "My webhook kept failing and deliveries are still returning errors.",
  "Project: Checkout Core",
  "Event ID: 8f03990f-4663-4b67-af48-5ae3ade35290",
  "Destination UUID: 131feaf0-15b8-489c-89f9-18fdfe96e769",
  "UTC window: 2026-12-21T10:00:00Z to 2026-12-21T10:05:00Z",
  "HTTP status: 503",
  "Authorization: Bearer fixture_sensitive",
  "OTP: 123456",
  'Payload: {"private":"do not copy"}',
].join("\n");

test("support handoff validates only supplied, safe metadata", () => {
  expect(handoffTopic("I don't want to talk to a human")).toBeNull();
  expect(explicitHumanRequest("How does human support work?")).toBe(false);
  expect(explicitHumanRequest('The manual says "talk to a human".')).toBe(false);
  expect(handoffTopic("How do I configure HTTP retries?")).toBeNull();
  expect(handoffTopic("My webhook failed", true)).toBe("integration");
  expect(handoffTopic("Please tell me about API pricing", true)).toBeNull();
  expect(handoffHref("account")).toBe("/support?topic=account#send-message");
  expect(extractHandoffContext(incident, "integration")).toEqual({
    projectName: "Checkout Core",
    eventId: "8f03990f-4663-4b67-af48-5ae3ade35290",
    destinationId: "131feaf0-15b8-489c-89f9-18fdfe96e769",
    utcWindow: ["2026-12-21T10:00:00Z", "2026-12-21T10:05:00Z"],
    httpStatus: "503",
  });
  expect(extractHandoffContext(incident, "account")).toEqual({});
  expect(extractHandoffContext([
    "Project: whsec_cannot_copy", "Event ID: whpc_cannot_copy",
    "Destination ID: https://private.invalid", "HTTP status: 600",
    "UTC window: 2026-02-30T00:00:00Z to 2026-03-03T10:05:00Z",
  ].join("\n"), "integration")).toEqual({});
});

for (const [message, topic] of [
  ["I lost my authenticator and recovery codes", "account"],
  [incident, "integration"],
] as const) {
  test("mobile support shows only a contextual " + topic + " ticket offer", async ({ page }) => {
    const mutations: string[] = [];
    await page.route("**/*", route => {
      const url = new URL(route.request().url());
      if (url.hostname !== "127.0.0.1") return route.abort();
      if (url.pathname.startsWith("/api/support")) {
        if (route.request().method() !== "GET") mutations.push(url.pathname);
        return route.fulfill({ status: 401, json: {} });
      }
      return route.continue();
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    await page.getByRole("button", { name: "Open Hookstride Support" }).click();
    const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
    await expect(dialog.getByRole("link", { name: /open support ticket form/i })).toHaveCount(0);
    await expect(dialog.getByRole("button", { name: /talk to a human/i })).toHaveCount(0);
    await dialog.getByLabel("Your support question").fill(message);
    await dialog.getByRole("button", { name: "Send question" }).click();
    const link = dialog.getByRole("link", { name: /open support ticket form/i });
    await expect(link).toHaveAttribute("href", handoffHref(topic));
    await link.click();
    await expect(page).toHaveURL(new RegExp("/support\\?topic=" + (topic === "integration" ? "api" : topic) + "#send-message$"));
    await expect(page.getByLabel("What can we help with?")).toHaveValue(topic);

    if (topic === "integration") {
      const draft = page.getByRole("textbox", { name: "Message", exact: true });
      await expect(draft).toHaveValue(/Project: Checkout Core[\s\S]*HTTP status: 503/);
      await expect(draft).not.toHaveValue(/Authorization|OTP|Payload|fixture_sensitive|123456/);
      const local = await page.evaluate(() => JSON.stringify(localStorage) + JSON.stringify(sessionStorage));
      expect(local).not.toContain("Checkout Core");
      expect(new URL(page.url()).searchParams.toString()).toBe("topic=api");
      await page.reload();
      await expect(page.getByRole("textbox", { name: "Message", exact: true })).toHaveValue("");
    }
    expect(mutations).toEqual([]);
  });
}


test("unverified explicit human request shows verification without a ticket", async ({ page }) => {
  const attempts: unknown[] = [];
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname.startsWith("/api/support")) {
      if (route.request().method() === "POST") {
        expect(url.pathname).toBe("/api/support/ai");
        attempts.push(route.request().postDataJSON());
      }
      return route.fulfill({ status: 401, json: {} });
    }
    return route.continue();
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  await dialog.getByLabel("Your support question").fill("Can I speak to a real human?");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect(dialog.getByRole("link", { name: /sign in to verify/i })).toHaveAttribute("href", "/login");
  await expect(dialog.getByRole("link", { name: /open support contact form/i })).toHaveAttribute("href", handoffHref("other"));
  await expect(dialog.getByText(/queued for a member/)).toHaveCount(0);
  expect(attempts).toEqual([{message: HUMAN_HANDOFF_MESSAGE,
    handoff_request_id: expect.stringMatching(/^[a-f0-9-]{36}$/)}]);
});

test("verified handoff keeps one attempt id on retry and stops AI only on the actual queue receipt", async ({ page }) => {
  const attempts: unknown[] = [];
  let claimed = false;
  let resolved = false;
  await page.clock.install();
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === "/api/support/ai" && route.request().method() === "POST") {
      attempts.push(route.request().postDataJSON());
      if (attempts.length === 1) return route.fulfill({ status: 503, json: {} });
      const action = {
        kind: "human_handoff", status: "open", assigned: false,
        ticket_id: "8f03990f-4663-4b67-af48-5ae3ade35290", reference: "HS-AABBCCDDEEFF",
      };
      return route.fulfill({ contentType: "text/event-stream",
        body: "event: action\ndata: " + JSON.stringify(action) + "\n\n",
      });
    }
    if (url.pathname === "/api/support/human") {
      expect(route.request().method()).toBe("GET");
      if (url.searchParams.has("ticket")) {
        expect(url.searchParams.get("ticket")).toBe("8f03990f-4663-4b67-af48-5ae3ade35290");
        return route.fulfill({ json: {
          id: "8f03990f-4663-4b67-af48-5ae3ade35290", reference: "HS-AABBCCDDEEFF",
          subject: "Human support request", description: "Support request fixture",
          updated_at: "2026-12-21T10:00:00Z", status: resolved ? "resolved" : claimed ? "in_progress" : "open",
          assigned: claimed, unread: false, email_required: false, messages: [], transcript: [],
          next_page: null, satisfaction: null,
        } });
      }
      return route.fulfill({ json: { inbox_version: 1, accepts_inbox_tickets: true, unread_count: 0 } });
    }
    if (url.pathname.startsWith("/api/support")) return route.fulfill({ status: 401, json: {} });
    return route.continue();
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  const question = dialog.getByLabel("Your support question");
  await question.fill("Please let me talk to a human. Authorization: fixture_secret");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect(question).toBeEnabled();
  await expect(dialog.getByText(/couldn’t confirm/)).toBeVisible();
  await dialog.getByRole("button", { name: "Retry handoff" }).click();
  await expect(dialog.getByText("Waiting for a support agent.")).toBeVisible();
  await expect(dialog.getByRole("button", { name: /Back to AI support/ })).toBeDisabled();
  await expect(question).toHaveCount(0);
  await expect(dialog.getByText("Assigned to a support agent.")).toHaveCount(0);
  claimed = true;
  await page.clock.runFor(15_100);
  await expect(dialog.getByText("Assigned to a support agent.")).toBeVisible();
  resolved = true;
  await page.clock.runFor(15_100);
  await expect(dialog.getByText("This support request is closed or resolved.")).toBeVisible();
  await dialog.getByRole("button", { name: /Back to AI support/ }).click();
  await expect(dialog.getByLabel("Your support question")).toBeEnabled();
  await expect(dialog.getByRole("button", { name: "Helpful answer" })).toHaveCount(0);
  expect(attempts).toHaveLength(2);
  expect(attempts[0]).toEqual({message: HUMAN_HANDOFF_MESSAGE, handoff_request_id: expect.stringMatching(/^[a-f0-9-]{36}$/)});
  expect(attempts[1]).toEqual(attempts[0]);
});
