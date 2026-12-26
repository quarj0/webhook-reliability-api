import { expect, test } from "@playwright/test";
import { FLEX_PACKS, PAYLOAD_CREDIT_BANDS, estimateTeamMonthlyUsd, estimateCustomMonthlyUsd } from "../../src/lib/billing-catalog";
import { confirmsHumanHandoff, declinesOrDescribesHandoff, explicitHumanRequest, extractHandoffContext, handoffHref, handoffTopic, HUMAN_HANDOFF_MESSAGE } from "../../src/lib/support-handoff";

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
  expect(explicitHumanRequest("I don't need a human")).toBe(false);
  expect(explicitHumanRequest("I need someone to ask")).toBe(true);
  expect(explicitHumanRequest("I need someone to ask about billing.")).toBe(true);
  expect(handoffTopic("I need someone to ask about billing.")).toBe("billing");
  expect(declinesOrDescribesHandoff("How do I use ‘talk to a person’? I don’t want to open a ticket.")).toBe(true);
  expect(explicitHumanRequest("I need to speak with a human about billing")).toBe(true);
  expect(explicitHumanRequest("How do I use “talk to a person”?")).toBe(false);
  expect(explicitHumanRequest("Talk to a person? I am just asking how it works")).toBe(false);
  expect(explicitHumanRequest("Talk to a human\nDo not submit a ticket")).toBe(false);
  expect(explicitHumanRequest("Talk to a person. Authorization: fixture_secret")).toBe(true);
  expect(explicitHumanRequest("Submit the request now")).toBe(false);
  expect(confirmsHumanHandoff("Submit the request now")).toBe(true);
  expect(confirmsHumanHandoff("yes")).toBe(false);
  expect(confirmsHumanHandoff("Submit the payment now")).toBe(false);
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
        body: "event: start\ndata: {\"conversation\":\"fixture-committed\"}\n\nevent: action\ndata: " + JSON.stringify(action) + "\n\n",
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
  await page.reload();
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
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


test("enterprise question followed by a guest human request verifies instead of inventing a ticket", async ({ page }) => {
  const requests: Record<string, unknown>[] = [];
  const first = "Can I get 1 million credits and what's the charge? Please compare Flex, Team and Custom.";
  const followup = "What will it cost for 1 million credits?";
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === "/api/support/ai" && route.request().method() === "POST") {
      const data = route.request().postDataJSON() as Record<string, unknown>;
      requests.push(data);
      if (data.handoff_request_id) return route.fulfill({ status: 401, json: {} });
      return route.fulfill({
        contentType: "text/event-stream",
        body: [
          ["start", {conversation: "fixture-enterprise", references: [{title: "Pricing", url: "/pricing"}]}],
          ["delta", {text: "- **Flex:** $62.00 prepaid.\n- **Team:** $57.50/30 days.\n- **Custom:** $100.00/month."}],
          ["done", {id: "answer-" + requests.length}],
        ].map(([name, data]) => "event: " + name + "\n" + "data: " + JSON.stringify(data) + "\n\n").join(""),
      });
    }
    if (url.pathname.startsWith("/api/support")) return route.fulfill({ status: 401, json: {} });
    return route.continue();
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  const question = dialog.getByLabel("Your support question");
  for (const text of [first, followup]) {
    await question.fill(text);
    await dialog.getByRole("button", { name: "Send question" }).click();
    await expect(question).toBeEnabled();
    await expect(dialog.getByText(/\$57.50/).last()).toBeVisible();
  }
  await question.fill("I need someone to ask about billing.");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect(dialog.getByRole("link", { name: /sign in to verify/i })).toBeVisible();
  await expect(dialog.getByText(/queued for a member/)).toHaveCount(0);
  const attempt = requests[2];
  expect(attempt).toMatchObject({ message: HUMAN_HANDOFF_MESSAGE,
    conversation: "fixture-enterprise", handoff_topic: "billing", handoff_request_id: expect.any(String) });
  await question.fill("Submit the request now");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect.poll(() => requests.length).toBe(4);
  expect(requests[3]).not.toHaveProperty("handoff_request_id");
  await question.fill("I need someone to ask about billing.");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect.poll(() => requests.length).toBe(5);
  expect(requests[4]).toEqual(attempt);
});

test("contextual support offer becomes a single explicit request, not another AI turn", async ({ page }) => {
  const requests: Record<string, unknown>[] = [];
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === "/api/support/ai" && route.request().method() === "POST") {
      const data = route.request().postDataJSON() as Record<string, unknown>;
      requests.push(data);
      if (data.handoff_request_id) return route.fulfill({ status: 401, json: {} });
      const frames = [
        ["start", {conversation: "fixture-offer", references: []}],
        ...(data.message === "This isn't helping." ? [["action", {kind: "ticket"}]] : []),
        ["delta", {text: "I can help with your request."}],
        ["done", {id: "answer-" + requests.length}],
      ];
      return route.fulfill({ contentType: "text/event-stream", body: frames.map(([name, data]) =>
        "event: " + name + "\ndata: " + JSON.stringify(data) + "\n\n").join("") });
    }
    if (url.pathname.startsWith("/api/support")) return route.fulfill({ status: 401, json: {} });
    return route.continue();
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  const question = dialog.getByLabel("Your support question");
  await question.fill("Submit the request now");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect(question).toBeEnabled();
  expect(requests[0]).not.toHaveProperty("handoff_request_id");
  await question.fill("This isn't helping.");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect(dialog.getByRole("button", { name: "Request a person" })).toBeVisible();
  await question.fill("Submit the request now");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect(dialog.getByRole("link", { name: /sign in to verify/i })).toBeVisible();
  expect(requests).toHaveLength(3);
  expect(requests[2]).toMatchObject({
    message: HUMAN_HANDOFF_MESSAGE, conversation: "fixture-offer",
  });
});


for (const width of [320, 390, 1280]) {
  for (const colorScheme of ["dark", "light"] as const) {
    test(`welcome and compact support controls ${width}px ${colorScheme}`, async ({ page }) => {
      await page.emulateMedia({ colorScheme });
      await page.setViewportSize({ width, height: 850 });
      await page.route("**/*", route => {
        const url = new URL(route.request().url());
        if (url.hostname !== "127.0.0.1") return route.abort();
        if (url.pathname.startsWith("/api/support")) return route.fulfill({ status: 401, json: {} });
        return route.continue();
      });
      await page.goto("/");
      await page.getByRole("button", { name: "Open Hookstride Support" }).click();
      const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
      await expect(dialog.getByText(/How can I help you today/)).toHaveCount(1);
      await expect(dialog.getByText(/AI assistant · human handoff/)).toHaveCount(0);
      await expect(dialog.getByRole("heading", { name: "Hookstride Support" })).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Conversation history" })).toBeVisible();
      const overflow = await dialog.evaluate(node => node.scrollWidth - node.clientWidth);
      expect(overflow).toBeLessThanOrEqual(1);
      // The live public widget must show one focus outline on the actual
      // composer control, never a second outline around textarea + Send.
      const input = dialog.getByLabel("Your support question");
      const composer = dialog.locator(".hs-support-composer");
      await input.click();
      await expect(input).toBeFocused();
      await expect(composer).toHaveCSS("outline-style", "none");
      await expect(input).toHaveCSS("outline-style", "solid");
      await expect(input).toHaveCSS("outline-width", "2px");
      await expect(input).toHaveCSS("outline-offset", "-1px");
      const ring = await input.evaluate(node => {
        const css = getComputedStyle(node);
        return { outline: css.outlineColor, border: css.borderTopColor, bg: css.backgroundColor };
      });
      expect(ring.outline).toBe(ring.border);
      expect(ring.outline).not.toBe(ring.bg);
      await expect(input).toHaveAttribute("placeholder", "Ask a question…");
      const emptyOverflow = await input.evaluate(node => node.scrollHeight - node.clientHeight);
      expect(emptyOverflow).toBeLessThanOrEqual(1);
      if (width <= 390) {
        await expect(input).toHaveCSS("font-size", "16px");
        expect((await input.boundingBox())?.height).toBeGreaterThanOrEqual(44);
        expect((await dialog.getByRole("button", { name: "Send question" }).boundingBox())?.height).toBeGreaterThanOrEqual(44);
      }
      await input.fill("Delivery question");
      await dialog.locator(".hs-support-footer").screenshot({ path: `test-results/public-source-design/support-composer-input-${width}-${colorScheme}.png` });
      // Keyboard Tab moves focus to Send, whose distinct focus indication
      // must survive even though the non-interactive form has no outline.
      await page.keyboard.press("Tab");
      const send = dialog.getByRole("button", { name: "Send question" });
      await expect(send).toBeFocused();
      await expect(send).toHaveCSS("outline-style", "solid");
      await expect(send).toHaveCSS("outline-width", "2px");
      await expect(composer).toHaveCSS("outline-style", "none");
      await dialog.locator(".hs-support-footer").screenshot({ path: `test-results/public-source-design/support-composer-send-${width}-${colorScheme}.png` });
      await input.fill("");
      await page.getByRole("button", { name: "Close support" }).click();
      await page.getByRole("button", { name: "Open Hookstride Support" }).click();
      await expect(dialog.getByText(/How can I help you today/)).toHaveCount(1);
    });
  }
}


test("public pricing and release support quote contract agree on reviewed vectors", () => {
  expect(FLEX_PACKS.map(pack => [pack.credits, pack.priceUsd])).toEqual([
    [25_000, 5], [100_000, 12.5], [250_000, 24.5], [1_000_000, 62],
  ]);
  expect(estimateTeamMonthlyUsd(1_000_000)).toEqual({totalUsd: 57.5, requiresSales: false});
  expect(estimateTeamMonthlyUsd(10_000_001).requiresSales).toBe(true);
  expect(estimateCustomMonthlyUsd({
    monthlyCredits: 1_000_000, projects: 10, retentionDays: 90, deliveriesPerSec: 50,
  }).totalUsd).toBe(100);
  expect(estimateCustomMonthlyUsd({
    monthlyCredits: 3_000_000, projects: 15, retentionDays: 120, deliveriesPerSec: 100,
  }).totalUsd).toBe(212.5);
  expect(PAYLOAD_CREDIT_BANDS.map(band => band.credits)).toEqual([1, 2, 3, 4]);
});


test("definitive guest rejection cannot poison handoff after sign-in", async ({ page }) => {
  const attempts: Record<string, unknown>[] = [];
  let authenticated = false;
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === "/api/support/ai" && route.request().method() === "POST") {
      const data = route.request().postDataJSON() as Record<string, unknown>;
      if (data.handoff_request_id) {
        attempts.push(data);
        if (!authenticated) return route.fulfill({ status: 401, json: {},
          headers: { "X-Hookstride-Handoff-Rejected": "authentication" } });
        expect(data).not.toHaveProperty("conversation");
        const action = {kind: "human_handoff", status: "open", assigned: false,
          ticket_id: "8f03990f-4663-4b67-af48-5ae3ade35290", reference: "HS-AABBCCDDEEFF"};
        return route.fulfill({ contentType: "text/event-stream",
          body: "event: start\ndata: {\"conversation\":\"verified-chat\"}\n\nevent: action\ndata: " +
            JSON.stringify(action) + "\n\n" });
      }
      return route.fulfill({contentType: "text/event-stream",
        body: 'event: start\ndata: {"conversation":"guest-chat"}\n\nevent: delta\ndata: {"text":"Pricing information."}\n\nevent: done\ndata: {"id":"guest-answer"}\n\n'});
    }
    if (url.pathname === "/api/support/human" && authenticated) {
      if (url.searchParams.has("ticket")) return route.fulfill({ json: {
        id: "8f03990f-4663-4b67-af48-5ae3ade35290", reference: "HS-AABBCCDDEEFF",
        subject: "Human support request", description: "Support fixture",
        updated_at: "2026-12-21T10:00:00Z", status: "open",
        assigned: false, unread: false, email_required: false,
        messages: [], transcript: [], next_page: null, satisfaction: null,
      } });
      return route.fulfill({ json: { inbox_version: 1, accepts_inbox_tickets: true, unread_count: 0 } });
    }
    if (url.pathname.startsWith("/api/support")) return route.fulfill({ status: authenticated ? 404 : 401, json: {} });
    return route.continue();
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  const question = dialog.getByLabel("Your support question");
  await question.fill("What are the plans?");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect(dialog.getByText("Pricing information.")).toBeVisible();
  await question.fill("I need someone to ask");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect(dialog.getByRole("link", { name: /sign in to verify/i })).toBeVisible();
  expect(attempts[0]).toMatchObject({conversation: "guest-chat"});
  expect(await page.evaluate(() => Object.keys(sessionStorage).some(k => k.includes("pending-public-handoff")))).toBe(false);
  authenticated = true;
  await page.reload();
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  await expect(dialog.getByText(/How can I help you today/)).toBeVisible();
  await dialog.getByLabel("Your support question").fill("Talk to a person");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect(dialog.getByText("Waiting for a support agent.")).toBeVisible();
  expect(attempts).toHaveLength(2);
  expect(attempts[1].handoff_request_id).not.toBe(attempts[0].handoff_request_id);
});

test("negative quoted how-to invalidates prior offer and ignores stale server action", async ({ page }) => {
  const requests: Record<string, unknown>[] = [];
  const decline = "How do I use ‘talk to a person’? I don’t want to open a ticket.";
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === "/api/support/ai" && route.request().method() === "POST") {
      const data = route.request().postDataJSON() as Record<string, unknown>;
      requests.push(data);
      if (data.handoff_request_id) return route.fulfill({ status: 401, json: {} });
      const frames = [
        ["start", {conversation: "fixture-decline", references: []}],
        ...(data.message === "This isn't helping." || data.message === decline ? [["action", {kind: "ticket"}]] : []),
        ["delta", {text: "Fixture response."}], ["done", {id: "answer-" + requests.length}],
      ];
      return route.fulfill({ contentType: "text/event-stream", body: frames.map(([name, data]) =>
        "event: " + name + "\n" + "data: " + JSON.stringify(data) + "\n\n").join("") });
    }
    if (url.pathname.startsWith("/api/support")) return route.fulfill({ status: 401, json: {} });
    return route.continue();
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  const question = dialog.getByLabel("Your support question");
  await question.fill("This isn't helping.");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect(dialog.getByRole("button", { name: "Request a person" })).toBeVisible();
  for (const message of [decline, "Submit the request now"]) {
    await question.fill(message);
    await dialog.getByRole("button", { name: "Send question" }).click();
    await expect(question).toBeEnabled();
    await expect(dialog.getByRole("button", { name: "Request a person" })).toHaveCount(0);
    await expect(dialog.getByRole("link", { name: /sign in to verify/i })).toHaveCount(0);
  }
  expect(requests).toHaveLength(3);
  expect(requests.every(data => !data.handoff_request_id)).toBe(true);
});

test("expired conversation cap offers a real fresh chat even if guest history is empty", async ({ page }) => {
  const requests: Record<string, unknown>[] = [];
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === "/api/support/ai" && route.request().method() === "POST") {
      const data = route.request().postDataJSON() as Record<string, unknown>;
      requests.push(data);
      if (data.conversation) return route.fulfill({ status: 429, json: {detail: "Start a new support conversation."} });
      const frames = [["start", {conversation: "fixture-" + requests.length, references: []}],
        ["delta", {text: "Fresh conversation reply."}], ["done", {id: "reply-" + requests.length}]];
      return route.fulfill({ contentType: "text/event-stream", body: frames.map(([name, data]) =>
        "event: " + name + "\n" + "data: " + JSON.stringify(data) + "\n\n").join("") });
    }
    if (url.pathname === "/api/support/ai" && url.searchParams.has("history"))
      return route.fulfill({ status: 200, json: {conversations: []} });
    if (url.pathname.startsWith("/api/support")) return route.fulfill({ status: 404, json: {} });
    return route.continue();
  });
  await page.setViewportSize({width:390,height:844});
  await page.goto("/");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  const question = dialog.getByLabel("Your support question");
  for (const message of ["How much is Flex?", "What about Team?"]) {
    await question.fill(message);
    await dialog.getByRole("button", { name: "Send question" }).click();
    await expect(question).toBeEnabled();
  }
  await expect(dialog.getByLabel("Conversation limit")).toBeVisible();
  await dialog.getByRole("button", {name:"Start a new conversation", exact:true}).click();
  await expect(dialog.getByLabel("Conversation limit")).toHaveCount(0);
  await question.fill("What about Custom?");
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect(dialog.getByText("Fresh conversation reply.")).toBeVisible();
  expect(requests[1]).toMatchObject({conversation:"fixture-1"});
  expect(requests[2]).not.toHaveProperty("conversation");
  await dialog.getByRole("button", {name:"Conversation history"}).click();
  await expect(dialog.getByText("No previous conversations for this project.")).toBeVisible();
  await dialog.getByRole("button", {name:"Start a new conversation", exact:true}).click();
  await expect(question).toBeVisible();
});

test("credential rejection gives safe actionable guidance without echoing the input", async ({ page }) => {
  const credential = "whsec_" + "f".repeat(32);
  const requests: Record<string, unknown>[] = [];
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === "/api/support/ai" && route.request().method() === "POST") {
      requests.push(route.request().postDataJSON());
      return route.fulfill({ status: 400, json: {
        message: ["Please remove credentials, verification codes and other secrets."],
      } });
    }
    if (url.pathname.startsWith("/api/support")) return route.fulfill({ status: 404, json: {} });
    return route.continue();
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Open Hookstride Support" }).click();
  const dialog = page.getByRole("dialog", { name: "Hookstride Support" });
  const question = dialog.getByLabel("Your support question");
  await question.fill("Is this signing secret safe? " + credential);
  await dialog.getByRole("button", { name: "Send question" }).click();
  await expect(dialog.getByText("[Message omitted for credential safety]", { exact: true })).toBeVisible();
  await expect(dialog.getByText(/If you pasted a real credential, rotate or revoke it/)).toBeVisible();
  await expect(dialog.getByText(credential)).toHaveCount(0);
  await expect(question).toHaveValue("");
  expect(requests).toHaveLength(1);
  expect(requests[0]).not.toHaveProperty("handoff_request_id");
});
