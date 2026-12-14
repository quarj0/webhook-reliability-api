import { expect, test, type Page } from "@playwright/test";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const project = process.env.HOOKSTRIDE_HOSTED_DEV_PROJECT ?? "";
const destination = process.env.HOOKSTRIDE_HOSTED_DEV_DESTINATION ?? "";
const foreignProject = process.env.HOOKSTRIDE_HOSTED_DEV_FOREIGN_PROJECT ?? "";
const foreignDestination = process.env.HOOKSTRIDE_HOSTED_DEV_FOREIGN_DESTINATION ?? "";
const scenario = process.env.HOOKSTRIDE_HOSTED_DEV_RECOVERY_STATE ?? "";
const fixtureEvent = process.env.HOOKSTRIDE_HOSTED_DEV_EVENT_TYPE ?? "fixture.soak";
if (!/^[a-zA-Z0-9_.-]{1,120}$/.test(fixtureEvent)) throw new Error("Invalid synthetic event type.");
const states = {
  paused: "Paused",
  open: "Temporarily unavailable",
  closed: "Circuit closed",
  not_observed: "Not yet observed",
  degraded: "Degraded",
  half_open_ready: "Recovery check eligible",
  probe_in_progress: "Checking recovery",
  unavailable: "Recovery measurements are currently unavailable.",
} as const;
if (![project,destination,foreignProject,foreignDestination].every(id => uuid.test(id)) ||
    project === foreignProject || destination === foreignDestination ||
    !Object.prototype.hasOwnProperty.call(states, scenario)) {
  throw new Error("Synthetic authorized and foreign fixture IDs and expected recovery state are required.");
}
const expected = states[scenario as keyof typeof states];
const base = "/dashboard/projects/" + project;
const recovery = base + "/destinations/" + destination + "/health";
const widths = [320, 390, 768, 1024, 1366, 1440];

async function readOnly(page: Page) {
  await page.route("**/*", async route => {
    const req = route.request();
    if (!["GET", "HEAD", "OPTIONS"].includes(req.method())) {
      await route.abort();
      return;
    }
    if (req.isNavigationRequest() &&
        new URL(req.url()).origin !== "https://hookstride-dev.quarjoba.workers.dev") {
      await route.abort();
      return;
    }
    await route.continue();
  });
}
async function open(page: Page, path: string, heading: string) {
  const response = await page.goto(path, { waitUntil: "domcontentloaded" });
  expect(response?.ok()).toBeTruthy();
  expect(new URL(page.url()).pathname).toBe(path.split("?")[0]);
  await expect(page.getByRole("heading", { name: heading, exact: true })).toBeVisible();
}
async function responsive(page: Page) {
  for (const colorScheme of ["light", "dark"] as const) {
    await page.setViewportSize({ width: 1440, height: 768 });
    const toggle = page.locator("button[data-hs-theme-toggle]:visible").first();
    await expect(toggle).toBeVisible();
    const targetLabel = colorScheme === "dark" ? "Switch to dark mode" : "Switch to light mode";
    // A full navigation renders light first, even with a saved dark theme.
    // Wait for the document and toggle to agree with the saved preference.
    await expect.poll(() => toggle.evaluate((button) => {
      const theme = document.documentElement.dataset.theme;
      const saved = localStorage.getItem("webhook-docs-theme");
      return (!saved || saved === theme) &&
        button.getAttribute("aria-pressed") === String(theme === "dark");
    })).toBe(true);
    await expect(async () => {
      if (await toggle.getAttribute("aria-label") === targetLabel) await toggle.click();
      await expect(page.locator("html")).toHaveAttribute("data-theme", colorScheme, { timeout: 1_000 });
    }).toPass({ timeout: 5_000 });
    await page.emulateMedia({ colorScheme });
    for (const width of widths) {
      await page.setViewportSize({ width, height: 768 });
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 3);
    }
  }
}

async function requireAnalytics(page: Page, days: "1" | "7") {
  await open(page, base + "/analytics?days=" + days, "Analytics");
  await expect(page.getByRole("navigation", { name: "Reporting window" })
    .getByRole("link", { name: days === "1" ? "1 day" : "7 days", exact: true }))
    .toHaveAttribute("aria-current", "page");
  const totals = page.locator('section[aria-labelledby="analytics-totals"]');
  const performance = page.locator('section[aria-labelledby="analytics-performance"]');
  const timing = page.locator('section[aria-labelledby="delivery-timing-heading"]');
  await expect(totals.getByRole("heading", { name: "Project delivery totals" })).toBeVisible();
  await expect(totals.getByText(/% of retained events were delivered/)).toBeVisible();
  await expect(performance.getByText("Accepted", { exact: true })).toBeVisible();
  await expect(performance.getByText("Delivery attempts", { exact: true })).toBeVisible();
  await expect(performance.getByText(/Terminal success uses completed deliveries/)).toBeVisible();
  await expect(timing.getByText(/measured attempts?/).first()).toBeVisible();
  await expect(timing.locator("dd").filter({ hasText: /[0-9] ms$/ }).first()).toBeVisible();
  await expect(page.getByText(/Delivery totals are temporarily unavailable|Delivery performance is temporarily unavailable|Detailed timing measurements are not available/)).toHaveCount(0);
}

test("hosted authenticated recovery, logs and analytics remain responsive under synthetic load", async ({ page }) => {
  await readOnly(page);
  const errors: string[] = [];
  page.on("pageerror", () => errors.push("uncaught client exception"));
  await open(page, base + "/destinations", "Webhook destinations");
  await responsive(page);
  await open(page, recovery, "Destination recovery");
  const health = page.locator("section").filter({ has: page.getByRole("heading", { name: "Recovery health", exact: true }) });
  await expect(health.getByText(expected, { exact: scenario !== "unavailable" })).toBeVisible();
  if (scenario === "paused") {
    await expect(health.getByText("Delivery is paused. Recovery will not override your pause.")).toBeVisible();
    await expect(health.getByText("Temporarily unavailable", { exact: true })).toHaveCount(0);
  }
  if (scenario !== "unavailable") {
    await expect(health.getByText("Outstanding deliveries", { exact: true })).toBeVisible();
    await expect(health.getByText(/not a promise of the next request/)).toBeVisible();
    if (process.env.HOOKSTRIDE_HOSTED_DEV_EXPECT_CAPPED === "1") {
      await expect(health.getByText("More than 10,000", { exact: true })).toBeVisible();
    }
  }
  await responsive(page);
  await open(page, base + "/events?event_type=" + encodeURIComponent(fixtureEvent), "Delivery inspector");
  const results = page.getByRole("region", { name: "Delivery results" });
  const fixtureRow = results.getByRole("table").getByText(fixtureEvent, { exact: true }).first();
  await expect(fixtureRow).toBeVisible();
  await expect(results.getByText(/Results unavailable|Delivery history is temporarily unavailable|Live updates are unavailable/)).toHaveCount(0);
  await responsive(page);
  await expect(fixtureRow).toBeVisible();
  await requireAnalytics(page, "7");
  await responsive(page);
  await requireAnalytics(page, "1");
  await responsive(page);
  await open(page, recovery, "Destination recovery");
  await expect(health.getByText(expected, { exact: scenario !== "unavailable" })).toBeVisible();
  expect(errors).toEqual([]);
});

test("foreign destination and project recovery views expose no private snapshot", async ({ page }) => {
  await readOnly(page);
  for (const path of [
    base + "/destinations/" + foreignDestination + "/health",
    "/dashboard/projects/" + foreignProject + "/destinations/" + foreignDestination + "/health",
  ]) {
    const response = await page.goto(path, { waitUntil: "domcontentloaded" });
    // A framework can stream a not-found page with status 200. In that
    // case verify the visible denial rather than accepting an empty page.
    if (response?.status() !== 404 && response?.status() !== 403) {
      await expect(page.getByText(/page could not be found|not found|access denied|don.t have access/i).first()).toBeVisible();
    }
    await expect(page.getByRole("heading", { name: "Recovery health", exact: true })).toHaveCount(0);
    await expect(page.getByText("Outstanding deliveries", { exact: true })).toHaveCount(0);
  }
});

test("anonymous recovery access requires authentication", async ({ browser, baseURL }) => {
  const context = await browser.newContext({ baseURL, serviceWorkers: "block" });
  try {
    const page = await context.newPage();
    await readOnly(page);
    await page.goto(recovery);
    await expect(page).toHaveURL(/\/login(?:\?|$)/);
    await expect(page.getByRole("heading", { name: "Recovery health", exact: true })).toHaveCount(0);
  } finally {
    await context.close();
  }
});


test("synthetic owner configuration screens fit mobile and desktop without mutations", async ({ page }) => {
  await readOnly(page);
  const errors: string[] = [];
  page.on("pageerror", () => errors.push("uncaught client exception"));
  // The explicitly configured fixture must be owned by the synthetic session.
  for (const [path, heading] of [
    [base + "/incoming", "Incoming webhooks"],
    [base + "/team", "Team & permissions"],
    [base + "/alerts", "Delivery alerts"],
    ["/dashboard/account", "Account settings"],
    ["/dashboard/security", "Authenticator"],
  ] as const) {
    await open(page, path, heading);
    await responsive(page);
  }
  await page.goto(base + "/billing", { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { name: /^Billing for / })).toBeVisible();
  await responsive(page);
  await page.goto(base + "/destinations/" + destination + "/delivery", { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { name: /^(Delivery contract|Delivery settings)$/ })).toBeVisible();
  await expect(page.getByLabel("Payload format")).toBeVisible();
  await responsive(page);
  expect(errors).toEqual([]);
});
