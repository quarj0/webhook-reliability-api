import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";

const site = "http://127.0.0.1:3213";
const project = "11111111-1111-1111-1111-111111111111";
const workspace = "22222222-2222-2222-2222-222222222222";
const primary = "33333333-3333-3333-3333-333333333333";
const secondary = "44444444-4444-4444-4444-444444444444";
const paused = "55555555-5555-5555-5555-555555555555";
const polling = "66666666-6666-6666-6666-666666666666";
const eventId = "77777777-7777-7777-7777-777777777777";
const key = "whrks_abcdeffedcba1234_" + "a".repeat(43);
const auth = "whrctl_fixture_not_a_real_token";

async function session(context: BrowserContext) {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const encrypted = Buffer.concat([cipher.update(JSON.stringify({ version: 1, token: auth, expiresAt: Date.now() + 600_000 })), cipher.final()]);
  await context.addCookies([{
    name: "hookstride_web_session", value: Buffer.concat([iv, cipher.getAuthTag(), encrypted]).toString("base64url"),
    url: site, httpOnly: true,
  }]);
}

async function mockStudio(page: Page, role: string, secondActive = () => true) {
  const target = (id: string, name: string, transport = "http", active = true, signing_protocol = "hookstride_hmac") =>
    ({ id, name, url: "https://receiver.example.invalid", transport, is_active: active, signing_protocol });
  await page.route("**/api/dashboard/delivery-stream**", route => route.fulfill({ status: 204 }));
  await page.route("**/api/dashboard/live**", route => {
    const section = new URL(route.request().url()).searchParams.get("section");
    if (!section) return route.fulfill({ json: {
      user:{id:"70ab5928-40d4-4d30-8f20-9f75851fc912",public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912", email: "fixture@example.invalid"},
      memberships: [{account_id: workspace, account_name: "Studio workspace", role}],
      projects: [{id: project, account_id: workspace, name: "Studio project", slug: "studio",
        role, is_active: true, environment: "production"}], capabilities: {},
    }});
    if (section === "destinations") return route.fulfill({ json: {
      results: [target(primary, "Default receiver"), target(secondary, "Standard receiver", "http", secondActive(), "standard_webhooks"),
        target(paused, "Paused receiver", "http", false), target(polling, "Queue receiver", "polling")],
      count: 4, hasNext: false, capabilities: {test: true, testStudio: true},
    } });
    if (section === "billing") return route.fulfill({json: {allowance: {
      effective_plan: "free", event_quota: 50000, allowance_window: "calendar_month",
      workspace_monthly_events: 17, workspace_events_accepted: 18, events_remaining: 49950,
    }}});
    if (section === "event-detail") return route.fulfill({json: {
      event: {id: eventId, endpoint: secondary, destination_name:"Standard receiver", event_type:"fixture.custom",
        status:"delivered", origin:"outbound", created_at:"2026-12-21T14:00:00Z", attempts: []},
    }});
    return route.fulfill({json: {results: [], count: 0, hasNext: false}});
  });
}

test("mobile Production toolbar dispatches the selected active HTTP destination and confirms the exact receipt", async ({page, context}) => {
  await session(context);
  await page.setViewportSize({width: 390, height: 844});
  let secondActive = true;
  await mockStudio(page, "developer", () => secondActive);
  const bodies: {request_id: string; workflow: string; event_type: string; payload_json: string}[] = [];
  await page.route(`**/api/projects/${project}/destinations/${secondary}/go-test`, async route => {
    expect(route.request().headers()["x-hookstride-delivery-key"]).toBe(key);
    const body = route.request().postDataJSON();
    bodies.push(body);
    if (bodies.length === 1) return route.fulfill({status: 503, json: {detail: "fixture timeout"}});
    secondActive = false; // Inventory refresh must not silently choose the default receiver.
    return route.fulfill({status: 202, json: {
      id: eventId, project, destination: secondary, workflow: "test_studio_v1", request_id: body.request_id,
    }});
  });
  await page.goto("/dashboard?mode=production&section=account");
  await page.getByRole("button", {name:"Send Test Event", exact:true}).click();
  await expect(page).toHaveURL(/section=test-studio/);
  const select = page.getByRole("combobox", {name:"Target Destination"});
  const studio = page.locator("form").filter({has:page.getByRole("heading", {name:"Delivery Parameters", exact:true})});
  await expect(select).toBeEnabled();
  await expect(page.getByRole("button", {name:"Dispatch Signed Test Event"})).toBeDisabled();
  await expect(select.locator("option")).toHaveText(["Choose an active receiver", "Default receiver", "Standard receiver"]);
  await select.selectOption(secondary);
  await expect(page.getByText("Direct API", {exact:true})).toBeVisible();
  await expect(page.getByText("Standard Webhooks signature", {exact:true})).toBeVisible();
  await expect(page.getByLabel("Simulated Receiver Response")).toHaveCount(0);
  const payload = page.getByRole("textbox", {name:"JSON Event Payload"});
  const field = page.locator('input[name="delivery_key"]');
  await expect(payload).toHaveValue(/"test": true/);
  const dispatch = page.getByRole("button", {name:"Dispatch Signed Test Event"});
  await payload.fill("{broken");
  await field.fill(key);
  await dispatch.click();
  await expect(studio.getByRole("alert")).toContainText("valid JSON");
  expect(bodies).toEqual([]);
  const raw = '{"value":9007199254740993}';
  await payload.fill(raw);
  await page.getByRole("textbox", {name:"Event Type"}).fill("fixture.custom");
  await field.fill(key);
  await dispatch.click();
  await expect(studio.getByRole("alert")).toContainText("may have been accepted");
  await expect(field).toHaveValue("");
  await field.fill(key);
  await dispatch.click();
  await expect(page.getByRole("status").filter({hasText:"Signed test accepted"})).toContainText("not a receiver confirmation");
  await expect(page.getByText(eventId, {exact:true})).toBeVisible();
  await expect(select).toHaveValue("");
  await expect(studio.getByText("The selected receiver is no longer active.", {exact:false})).toBeVisible();
  expect(bodies).toHaveLength(2);
  expect(bodies[1]).toEqual(bodies[0]);
  expect(bodies[1]).toMatchObject({event_type:"fixture.custom", payload_json:raw, workflow:"test_studio_v1"});
  const secrets = await page.evaluate(() => JSON.stringify({...sessionStorage, ...localStorage}));
  expect(secrets).not.toContain(key);
  expect(secrets).not.toContain(raw);
  await page.getByRole("button", {name:"Inspect event", exact:true}).click();
  await expect(page).toHaveURL(/section=logs/);
});

test("Production viewers see a reason, never an editable key field or enabled dispatch", async ({page, context}) => {
  await session(context);
  await mockStudio(page, "viewer");
  await page.goto("/dashboard?mode=production&section=test-studio");
  await expect(page.getByText("Your project role can view destinations but cannot dispatch a test.")).toBeVisible();
  await expect(page.getByRole("button", {name:"Dispatch Signed Test Event"})).toBeDisabled();
  await expect(page.locator('input[name="delivery_key"]')).toHaveCount(0);
});

test("Production Overview opens live Studio and Sources never display preview creation controls", async ({page, context}) => {
  await session(context);
  await mockStudio(page, "developer");
  await page.goto("/dashboard?mode=production&section=overview");
  await expect(page.getByRole("button", {name:"Dispatch Synthetic Event",exact:true})).toHaveCount(0);
  await page.getByRole("button", {name:"Send Test Event",exact:true}).last().click();
  await expect(page).toHaveURL(/section=test-studio/);
  await expect(page.getByRole("heading", {name:"Delivery Parameters", exact:true})).toBeVisible();
  await page.goto("/dashboard?mode=production&section=sources");
  await expect(page.getByRole("heading", {name:/Inbound Webhook Sources/})).toBeVisible();
  await expect(page.getByRole("button", {name:/Sample Sources/})).toHaveCount(0);
});
