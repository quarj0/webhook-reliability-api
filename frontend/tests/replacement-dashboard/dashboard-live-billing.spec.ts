import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { authenticatedReturnDestination } from "../../src/lib/support-ticket";
import { billingReturnDestination, billingSignInDestination } from "../../src/lib/dashboard-billing-return";

const site = "http://127.0.0.1:3213";
const workspaceId = "22222222-2222-2222-2222-222222222222";
const firstId = "11111111-1111-1111-1111-111111111111";
const billingId = "33333333-3333-3333-3333-333333333333";
const foreignId = "44444444-4444-4444-4444-444444444444";
const receipt = "whr_a15b700facade0000000000000000001";
const callback = (project = billingId) => `/dashboard/projects/${project}/billing?reference=${receipt}&trxref=${receipt}`;

async function dashboardSession(context: BrowserContext) {
  const env = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(env).digest(), iv);
  const data = Buffer.concat([cipher.update(JSON.stringify({
    version: 1, token: "whrctl_fixture_not_a_real_token", expiresAt: Date.now() + 600_000,
  })), cipher.final()]);
  await context.addCookies([{
    name: "hookstride_web_session", value: Buffer.concat([iv, cipher.getAuthTag(), data]).toString("base64url"),
    url: site, httpOnly: true,
  }]);
}

function billingFixture({ active = false, paid = false } = {}) {
  return {
    plan_quote_verification: true,
    free_monthly_event_quota: 42000,
    subscription: {
      plan_code: active ? "team" : "free", provider: "direct", status: "active",
      current_period_end: active ? new Date(Date.now() + 86_400_000).toISOString() : null,
      flex_credits: 0, auto_renew: active, auto_renew_available: true,
    },
    plans: {
      team: { amount_major: 173, currency: "GHS", billing_kind: "prepaid",
        description: "Current backend Team offer", monthly_event_quota: 250000, credits_per_purchase: 0 },
      flex: { amount_major: 59, currency: "GHS", billing_kind: "credits",
        description: "Current backend Flex offer", monthly_event_quota: null, credits_per_purchase: 25000 },
    },
    records: [{ reference: receipt, plan_code: "team", currency: "GHS", amount_minor: 17300,
      status: paid ? "succeeded" : "pending", created_at: "2026-12-20T12:00:00Z" }],
  };
}

async function mountApis(page: Page, role = "owner") {
  const allowance = { allowance_type: "monthly", effective_plan: "free", events_remaining: 41990, event_quota: 42000, flex_credits_remaining: 0 };
  await page.route("**/api/dashboard/live**", route => {
    const section = new URL(route.request().url()).searchParams.get("section");
    if (section === "billing") return route.fulfill({ json: { allowance } });
    if (section) return route.fulfill({ json: {} });
    return route.fulfill({ json: {
      user: { id: 12, email: "fixture@example.invalid" },
      memberships: [{ account_id: workspaceId, account_name: "Isolated billing workspace", role }],
      projects: [[firstId, "First project"], [billingId, "Paid project"]].map(([id, name]) => ({
        id, name, slug: name, account_id: workspaceId, role, is_active: true, environment: "production",
      })),
    } });
  });
}

test("billing return parser preserves only a canonical project and valid receipt", () => {
  const destination = billingReturnDestination(billingId, receipt);
  expect(billingSignInDestination(destination)).toBe(destination);
  expect(authenticatedReturnDestination(destination)).toBe(destination);
  expect(authenticatedReturnDestination("https://example.invalid/" + destination)).toBeNull();
  for (const bad of [
    "https://example.invalid/dashboard?mode=production&section=billing",
    "/dashboard?mode=testing&section=billing&billing_project=" + billingId,
    destination + "&next=https://example.invalid",
    destination + "&billing_project=" + foreignId,
    destination + "&reference=duplicate",
  ]) expect(billingSignInDestination(bad)).toBeNull();
});

test("signed owner sees backend offers and opens only confirmed mocked checkout", async ({page, context}) => {
  await dashboardSession(context);
  await mountApis(page);
  const actions: unknown[] = [];
  const requests: string[] = [];
  await page.route("**/api/control/projects/**/billing**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    requests.push(path);
    if (path.endsWith("/usd-quote")) return route.fulfill({ status: 404, json: {} });
    if (request.method() === "GET") return route.fulfill({ json: billingFixture() });
    expect(path).toBe(`/api/control/projects/${firstId}/billing/checkout`);
    actions.push(request.postDataJSON());
    return route.fulfill({ json: { authorization_url: "https://checkout.paystack.com/synthetic-billing-only" } });
  });
  await page.route("https://checkout.paystack.com/**", route => route.fulfill({
    contentType: "text/html", body: "<title>Mock checkout</title><h1>Synthetic checkout only</h1>",
  }));
  await page.goto("/dashboard?mode=production&section=billing");
  await expect(page.getByRole("button", { name: "Plans & credits" })).toBeVisible();
  await expect(page.getByText("41,990", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Payment history" }).click();
  await expect(page.getByText(receipt, { exact: true })).toBeVisible();
  await expect(page.getByText(/PREVIEW_FLEX|\$2\.99 per 25,000/)).toHaveCount(0);
  await page.getByRole("button", { name: "Plans & credits" }).click();
  const checkout = page.getByRole("button", { name: /Upgrade to Team/ });
  await expect(checkout).toBeEnabled();
  page.once("dialog", dialog => {
    expect(dialog.message()).toMatch(/Continue to Paystack/);
    expect(dialog.message()).toMatch(/173/);
    void dialog.accept();
  });
  await checkout.click();
  await expect(page.getByRole("heading", { name: "Synthetic checkout only" })).toBeVisible();
  expect(actions).toEqual([{ plan_code: "team", auto_renew: false, expected_plan_amount_minor: 17300, expected_plan_currency: "GHS" }]);
  expect(requests.every(path => path.startsWith(`/api/control/projects/${firstId}/billing`))).toBe(true);
});

test("payment return verifies only the matching receipt and project", async ({page, context, request}) => {
  const anonymous = await request.get(site + callback(), { maxRedirects: 0 });
  expect(anonymous.status()).toBe(307);
  const location = new URL(anonymous.headers().location, site);
  expect(location.pathname).toBe("/login");
  expect(location.searchParams.get("next")).toBe(billingReturnDestination(billingId, receipt));
  await dashboardSession(context);
  await mountApis(page);
  const scope: string[] = [];
  let verified = false;
  await page.route("**/api/control/projects/**/billing**", async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    scope.push(path);
    if (path.endsWith("/usd-quote")) return route.fulfill({ status: 404, json: {} });
    if (req.method() === "GET") return route.fulfill({ json: billingFixture({ paid: verified }) });
    expect(path).toBe(`/api/control/projects/${billingId}/billing/verify`);
    expect(req.postDataJSON()).toEqual({ reference: receipt });
    verified = true;
    return route.fulfill({ json: { status: "succeeded" } });
  });
  await page.goto(callback());
  await expect(page.getByText("Payment return for Paid project.")).toBeVisible();
  await expect.poll(() => verified).toBe(true);
  await expect(page.getByText("Payment confirmed. Your billing has been updated.")).toBeVisible();
  expect(scope.every(path => path.startsWith(`/api/control/projects/${billingId}/billing`))).toBe(true);
  scope.length = 0;
  await page.goto(callback(foreignId));
  await expect(page.getByText(/Billing is unavailable for this project/)).toBeVisible();
  expect(scope).toEqual([]);
});

test("owner renewal uses the scoped DELETE and Testing exposes no payment controls", async ({page, context}) => {
  await dashboardSession(context);
  await mountApis(page);
  await page.route("**/api/dashboard/testing**", route => route.fulfill({status: 503, json: {}}));
  let renewed = true;
  const cancellations: string[] = [];
  await page.route("**/api/control/projects/**/billing**", route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/usd-quote")) return route.fulfill({status: 404, json: {}});
    if (request.method() === "DELETE") {
      cancellations.push(path);
      renewed = false;
      return route.fulfill({json: {auto_renew: false}});
    }
    const snapshot = billingFixture({active: true});
    snapshot.subscription.auto_renew = renewed;
    return route.fulfill({json: snapshot});
  });
  await page.goto("/dashboard?mode=production&section=billing");
  const control = page.getByRole("button", {name: "Turn off automatic renewal"});
  await expect(control).toBeVisible();
  page.once("dialog", dialog => void dialog.accept());
  await control.click();
  await expect(control).toHaveCount(0);
  expect(cancellations).toEqual([`/api/control/projects/${firstId}/billing/renewal`]);
  await page.goto("/dashboard?mode=testing&section=billing");
  await expect(page.getByText(/Testing does not initiate payments/)).toBeVisible();
  await expect(page.getByRole("link", {name: "Open Production Billing"})).toHaveAttribute("href", "/dashboard?mode=production&section=billing");
  await expect(page.getByRole("button", {name:/Buy credits|Upgrade to Team|Turn off automatic renewal/})).toHaveCount(0);
});

test("viewer sees verified usage but neither owner checkout nor payment history", async ({page, context}) => {
  await dashboardSession(context);
  await mountApis(page, "viewer");
  let financeRequests = 0;
  await page.route("**/api/control/projects/**/billing**", route => {
    financeRequests++;
    return route.fulfill({status: 403, json: {}});
  });
  await page.goto("/dashboard?mode=production&section=billing");
  await expect(page.getByText(/Only workspace owners can view payment history/)).toBeVisible();
  await expect(page.getByText(/41,990/)).toBeVisible();
  await expect(page.getByRole("button", {name:/Buy credits|Plans & credits|Payment history/})).toHaveCount(0);
  expect(financeRequests).toBe(0);
});
