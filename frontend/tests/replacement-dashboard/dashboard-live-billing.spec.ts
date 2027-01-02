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

async function dashboardSession(context: BrowserContext, token = "whrctl_fixture_not_a_real_token", cookieOrigin = site) {
  const env = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(env).digest(), iv);
  const data = Buffer.concat([cipher.update(JSON.stringify({
    version: 1, token, expiresAt: Date.now() + 600_000,
  })), cipher.final()]);
  await context.addInitScript(() => localStorage.setItem("hookstride:display-currency:v1", "GHS"));
  await context.addCookies([{
    name: "hookstride_web_session", value: Buffer.concat([iv, cipher.getAuthTag(), data]).toString("base64url"),
    url: cookieOrigin, httpOnly: true,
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
  await expect(page.getByRole("region", { name: "Billing plans" })).toBeVisible();
  await expect(page.getByText("41,990", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Prepaid & Subscription Payment History" })).toBeVisible();
  await expect(page.getByText(receipt, { exact: true })).toBeVisible();
  await expect(page.getByText(/PREVIEW_FLEX|\$2\.99 per 25,000/)).toHaveCount(0);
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
  const verifications: string[] = [];
  let verified = false;
  await page.route("**/api/control/projects/**/billing**", async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    scope.push(path);
    if (path.endsWith("/usd-quote")) return route.fulfill({ status: 404, json: {} });
    if (req.method() === "GET") return route.fulfill({ json: billingFixture({ paid: verified }) });
    expect(path).toBe(`/api/control/projects/${billingId}/billing/verify`);
    verifications.push(path);
    expect(req.postDataJSON()).toEqual({ reference: receipt });
    verified = true;
    return route.fulfill({ json: { status: "succeeded" } });
  });
  await page.goto(callback());
  await expect(page.getByText("Payment return for Paid project.")).toBeVisible();
  await expect.poll(() => verified).toBe(true);
  await expect(page.getByText("Payment confirmed. Your billing has been updated.")).toBeVisible();
  expect(scope.every(path => path.startsWith(`/api/control/projects/${billingId}/billing`))).toBe(true);
  await page.goto(callback(foreignId));
  await expect(page.getByText(/Billing is unavailable for this project/)).toBeVisible();
  // A previous authorized refresh can still finish during navigation, but a
  // foreign receipt must never fetch or verify against any other project.
  expect(scope.every(path => path.startsWith(`/api/control/projects/${billingId}/billing`))).toBe(true);
  expect(verifications.length).toBeGreaterThan(0);
  expect(verifications.every(path => path === `/api/control/projects/${billingId}/billing/verify`)).toBe(true);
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
  await expect(page.getByRole("button", {name:/Buy Flex credits|Upgrade to Team|Payment history/})).toHaveCount(0);
  expect(financeRequests).toBe(0);
});


for (const viewport of [{width: 1366, height: 768}, {width: 390, height: 844}, {width: 320, height: 740}]) {
  test(`verified Billing keeps the same plan cards and payment history at ${viewport.width}px`, async ({page, context}) => {
    await page.setViewportSize(viewport);
    await dashboardSession(context);
    await mountApis(page);
    const posts: unknown[] = [];
    await page.route("**/api/control/projects/**/billing**", async route => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      if (path.endsWith("/usd-quote")) return route.fulfill({ status: 404, json: {} });
      if (req.method() !== "GET") {
        posts.push(req.postDataJSON());
        return route.fulfill({ status: 409, json: {detail: "Fixture price changed."} });
      }
      return route.fulfill({json: {
        ...billingFixture(), flex_max_bundles_per_checkout: 4, free_monthly_event_quota: 50000,
        workspace_allowance: {effective_plan: "free", allowance_type: "monthly", allowance_window: "calendar_month",
          workspace_monthly_events: 0, event_quota: 50000, events_remaining: 50000, flex_credits_remaining: null,
          workspace_events_accepted: 0, workspace_go_events_reconciled: 0, workspace_go_events_reserved: 1000},
      }});
    });
    await page.goto("/dashboard?mode=production&section=billing");
    const plans = page.getByRole("region", {name: "Billing plans"});
    await expect(plans.getByRole("heading")).toHaveText(["Free", "Flex", "Team"]);
    const boxes = await plans.getByRole("article").evaluateAll(articles =>
      articles.map(article => { const {x, y, width} = article.getBoundingClientRect(); return {x, y, width}; }));
    expect(boxes.every(box => box.width > 100)).toBe(true);
    if (viewport.width > 768) {
      expect(boxes[0].y).toBe(boxes[2].y);
      expect(boxes[0].x).toBeLessThan(boxes[2].x);
    } else {
      expect(boxes[0].x).toBe(boxes[2].x);
      expect(boxes[0].y).toBeLessThan(boxes[2].y);
    }
    await expect(page.getByRole("navigation", {name: "Billing sections"})).toHaveCount(0);
    await expect(page.getByRole("region", {name: "Purchase Prepaid Credits of Choice"})).toBeVisible();
    await expect(page.getByRole("region", {name: "Workspace allowance"})).toHaveCount(0);
    const history = page.getByRole("region", {name: "Payment history table"});
    await expect(history.getByText(receipt, {exact:true})).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(viewport.width + 1);
    if (viewport.width <= 390) expect(await history.evaluate(node => node.scrollWidth)).toBeGreaterThan(await history.evaluate(node => node.clientWidth));
    const purchase = plans.getByRole("button", {name: "Buy Flex credits"});
    await expect(purchase).toBeEnabled();
    page.once("dialog", dialog => {
      expect(dialog.message()).toMatch(/59/);
      void dialog.accept();
    });
    await purchase.click();
    await expect(page.getByText("The current price has not been verified.", {exact:false})).toBeVisible();
    await expect(purchase).toBeDisabled();
    expect(posts).toEqual([{plan_code:"flex", auto_renew:false, expected_plan_amount_minor:5900,
      expected_plan_currency:"GHS", flex_bundles:1, expected_flex_credits:25000}]);
  });
}

test("signed HTTPS Billing uses the real BFF and scoped TLS upstream for a fixture-only checkout", async ({browser}) => {
  const tlsSite = "https://127.0.0.1:3215";
  const context = await browser.newContext({ignoreHTTPSErrors:true});
  try {
    await dashboardSession(context, "whrctl_billing_owner_fixture_only", tlsSite);
    const page = await context.newPage();
    // The signed session, inventory and billing routes go through Next's real
    // BFF. Only this final third-party navigation is intercepted.
    await page.route("https://checkout.paystack.com/**", route => {
      expect(route.request().url()).toBe("https://checkout.paystack.com/synthetic-billing-bff-only");
      return route.fulfill({contentType:"text/html", body:"<h1>Signed BFF checkout fixture only</h1>"});
    });
    await page.goto(tlsSite + "/dashboard?mode=production&section=billing");
    await expect(page.getByRole("option", {name:"Billing BFF fixture project", selected:true})).toHaveCount(1);
    await page.getByLabel("Credits to buy").selectOption("2");
    const plans = page.getByRole("region", {name: "Billing plans"});
    page.once("dialog", dialog => {
      expect(dialog.message()).toMatch(/118/);
      void dialog.accept();
    });
    const receipt = page.waitForResponse(res =>
      res.url() === tlsSite + "/api/control/projects/" + firstId + "/billing/flex-checkout" && res.request().method() === "POST");
    await plans.getByRole("button", {name: /Buy Flex credits|Top up Flex credits/}).click();
    expect((await receipt).status()).toBe(200);
    await expect(page.getByRole("heading", {name:"Signed BFF checkout fixture only"})).toBeVisible();
  } finally {
    await context.close();
  }
});

test("legacy GHS checkout stays distinct from current public USD prices", async ({page,context}) => {
  await dashboardSession(context);
  await mountApis(page);
  const snapshot = billingFixture();
  Object.assign(snapshot.plans.flex, {amount_major:30,credits_per_purchase:10000});
  Object.assign(snapshot.plans.team, {amount_major:99,monthly_event_quota:100000});
  await page.route("**/api/control/projects/**/billing**", route =>
    route.request().url().endsWith("/usd-quote") ? route.fulfill({status:404,json:{}}) :
      route.fulfill({json:{...snapshot,free_monthly_event_quota:1000}}));
  await page.goto("/dashboard?mode=production&section=billing");
  const plans = page.getByRole("region",{name:"Billing plans"});
  await expect(plans).toContainText("USD 5.00");
  await expect(plans).toContainText("USD 35.00");
  await expect(plans).toContainText("50,000 events / month");
  await expect(plans).toContainText("GHS 30.00 for 10,000 credits");
  await expect(plans).toContainText("GHS 99.00 for 100,000 events");
});
