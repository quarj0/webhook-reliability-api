import { expect, test, type Page, type Locator } from "@playwright/test";
import { createCipheriv, createHash, randomBytes } from "node:crypto";
import backendFixture from "../fixtures/continuity_pricing_v2.json" with { type: "json" };
import clientCatalog from "../../src/data/continuity-pricing-v2.json" with { type: "json" };
import {
  candidatePricingCatalog, estimateCandidate, payloadCreditUnits, planningQuote,
  type CandidateInput, type CandidatePlanningRequest,
} from "../../src/lib/continuity-pricing-proposal";

test("draft prices and quotes match every generated Python backend vector", () => {
  expect(clientCatalog.catalog).toEqual(backendFixture.catalog);
  expect(candidatePricingCatalog.paymentAvailable).toBe(false);
  expect(backendFixture.vectors).toHaveLength(31);
  for (const { request, quote } of backendFixture.vectors) {
    const result = planningQuote(request as CandidatePlanningRequest);
    expect(result, JSON.stringify(request)).toEqual(quote);
    expect(result.line_items.reduce((sum, row) => sum + row.amount_cents, 0)).toBe(result.amount_cents);
    expect(result.payment_available).toBe(false);
  }
});

test("prospective payload credits and exact Custom configuration reject unsafe or noncatalog values", () => {
  for (const [bytes, units] of [[0,1],[65536,1],[65537,2],[131072,2],[131073,3],[196608,3],[196609,4],[262144,4]]) {
    expect(payloadCreditUnits(bytes)).toBe(units);
  }
  for (const bytes of [-1, 0.5, 262145, Number.NaN, Number.MAX_SAFE_INTEGER + 1]) expect(() => payloadCreditUnits(bytes)).toThrow();
  for (const request of [
    { plan: "free", event_units: 50001 },
    { plan: "team", event_units: 10000001 },
    { plan: "team", event_units: 0, workspace_projects: 11 },
    { plan: "flex", event_units: 50000 },
    { plan: "custom", event_units: 1, retention_days: -1 },
    { plan: "custom", event_units: 1, retention_days: 6 },
    { plan: "custom", event_units: 1, retention_days: 7.5 },
    { plan: "custom", event_units: 1, retention_days: 91 },
    { plan: "custom", event_units: 1, retention_days: 361 },
    { plan: "custom", event_units: 1, delivery_capacity_per_second: 51 },
    { plan: "custom", event_units: 1, workspace_projects: 51 },
    { plan: "custom", event_units: NaN },
  ] as CandidatePlanningRequest[]) expect(() => planningQuote(request)).toThrow();

  for (let days = 7; days <= 90; days++) {
    const quote = planningQuote({plan:"custom",event_units:1000000,retention_days:days});
    expect(quote.retention_days).toBe(days);
    expect(quote.amount_cents).toBe(10000);
    expect(quote.line_items.find(line=>line.code==="additional_retention")?.amount_cents).toBe(0);
  }
  const input: CandidateInput = {
    plan: "custom", outboundEvents: 3000000, inboundNotifications: 0, fanoutDestinations: 1,
    outboundPayloadBytes: 65536, inboundPayloadBytes: 65536, flexQuantity: 25000,
    projects: 15, retentionDays: 120, throughputPerSecond: 100,
  };
  expect(estimateCandidate(input)).toMatchObject({ ok: true, units: 3000000, totalCents: 21250 });
  expect(estimateCandidate({ ...input, outboundEvents: 10, fanoutDestinations: 3, outboundPayloadBytes: 65537, inboundNotifications: 10, inboundPayloadBytes: 262144 })).toMatchObject({ ok: true, units: 100 });
  expect(estimateCandidate({ ...input, outboundEvents: 3000000, outboundPayloadBytes: 262144 })).toMatchObject({ ok: false });
  expect(estimateCandidate({ ...input, fanoutDestinations: Number.MAX_SAFE_INTEGER })).toMatchObject({ ok: false });
  expect(estimateCandidate({ ...input, plan: "flex", flexQuantity: 25000 })).toMatchObject({ ok: false });
  expect(estimateCandidate({ ...input, plan: "flex", outboundEvents: 25000, flexQuantity: 25000 })).toMatchObject({ ok: true, totalCents: 500 });
});


const site = "http://127.0.0.1:3213";
function signedSessionCookie() {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const body = Buffer.concat([cipher.update(JSON.stringify({version:1,token:"whrctl_fixture_not_a_real_token",expiresAt:Date.now()+30*60_000}),"utf8"),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),body]).toString("base64url");
}

async function isolated(page: Page) {
  const requests: string[] = [];
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    requests.push(url.pathname);
    return url.origin === site ? route.continue() : route.abort();
  });
  return requests;
}

async function noHorizontalOverflow(page: Page, section: Locator) {
  await expect(section).toBeVisible();
  expect(await section.evaluate(element => {
    const r = element.getBoundingClientRect();
    return r.left >= -2 && r.right <= innerWidth + 2 && element.scrollWidth <= element.clientWidth + 2;
  })).toBe(true);
}

async function contrast(locator: Locator) {
  return locator.evaluate(element => {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 1;
    const pixel = canvas.getContext("2d")!;
    const channels = (value: string) => {
      pixel.clearRect(0, 0, 1, 1);
      pixel.fillStyle = value;
      pixel.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = pixel.getImageData(0, 0, 1, 1).data;
      return [r, g, b, a / 255];
    };
    const composite = (over: number[], under: number[]) =>
      [0, 1, 2].map(channel => over[channel] * over[3] + under[channel] * (1 - over[3]));
    const layers: number[][] = [];
    for (let node: Element | null = element; node; node = node.parentElement) {
      layers.unshift(channels(getComputedStyle(node).backgroundColor));
    }
    const background = layers.reduce((under, over) => composite(over, under), [255, 255, 255]);
    const foreground = composite(channels(getComputedStyle(element).color), background);
    const luminance = (rgb: number[]) => rgb.map(n => n/255).map(n => n<=.04045 ? n/12.92 : ((n+.055)/1.055)**2.4)
      .reduce((sum, n, channel) => sum + n*[.2126,.7152,.0722][channel],0);
    const a=luminance(background), b=luminance(foreground);
    return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
  });
}

test("public pricing shows separate Custom proposal and exact draft estimator without changing current rate controls", async ({ page }) => {
  const requests = await isolated(page);
  await page.goto("/pricing");
  const main = page.locator("main");
  const card = main.getByTestId("custom-plan-proposal");
  const explorer = main.getByTestId("candidate-pricing-explorer");
  await expect(card).toContainText("From");
  await expect(card).toContainText("$100.00");
  await expect(card).toContainText("1,000,000 included credits");
  await expect(card).toContainText("Not available for purchase.");
  await expect(main.getByRole("link", {name:"Buy credits in workspace"})).toBeVisible();
  // Keep the active published offers and legacy calculator unchanged.
  await expect(main.getByText("$2.99", {exact:true})).toBeVisible();
  await expect(main.getByText("$16.99", {exact:true})).toBeVisible();
  const legacyTotal = await main.getByText("Flex bundle equivalent",{exact:true}).locator("..").innerText();
  await card.getByRole("link", {name:"Estimate Custom"}).click();
  await expect(page).toHaveURL(/\/pricing#custom-planning$/);
  await expect(explorer.getByTestId("candidate-total")).toHaveText("$100.00");
  await expect(card).toContainText("7–90 days included retention");
  await expect(explorer.getByLabel("Retention days",{exact:true})).toHaveValue("90");
  for (const days of ["7","8","89","90"]) {
    await explorer.getByLabel("Retention days",{exact:true}).fill(days);
    await expect(explorer.getByTestId("candidate-total")).toHaveText("$100.00");
  }
  for (const days of ["6","-1","7.5","91","361"]) {
    await explorer.getByLabel("Retention days",{exact:true}).fill(days);
    await expect(explorer.getByRole("alert")).toContainText("whole days");
    await expect(explorer.getByTestId("candidate-total")).toHaveCount(0);
  }
  const before = requests.length;
  await explorer.getByRole("button", {name:"Load Custom example"}).click();
  await expect(explorer.getByTestId("candidate-total")).toHaveText("$212.50");
  await explorer.getByLabel("Retention days",{exact:true}).fill("91");
  await expect(explorer.getByRole("alert")).toContainText("30-day steps");
  await expect(explorer.getByTestId("candidate-total")).toHaveCount(0);
  await explorer.getByLabel("Retention days",{exact:true}).fill("120");
  await explorer.getByLabel("Shared throughput target (deliveries/second)").fill("51");
  await expect(explorer.getByRole("alert")).toContainText("25 events/second steps");
  await explorer.getByLabel("Shared throughput target (deliveries/second)").fill("100");
  await explorer.getByLabel("Outbound events per period (including manual replays)").fill("10000001");
  await expect(explorer.getByRole("alert")).toContainText("calculator limit");
  await expect(explorer.getByTestId("candidate-total")).toHaveCount(0);
  await explorer.getByLabel("Outbound events per period (including manual replays)").fill("10");
  await explorer.getByLabel("Destinations per outbound event").fill("3");
  await explorer.getByLabel("Uncompressed bytes per outbound event").fill("65537");
  await explorer.getByLabel("Accepted inbound notifications per period").fill("10");
  await explorer.getByLabel("Uncompressed bytes per inbound notification").fill("262144");
  await expect(explorer.getByText("Estimated credit units",{exact:true}).locator("..")).toContainText("100");
  await explorer.getByLabel("Uncompressed bytes per outbound event").fill("262145");
  await expect(explorer.getByRole("alert")).toContainText("Payload size");
  await explorer.getByLabel("Uncompressed bytes per outbound event").fill("65536");
  await explorer.getByRole("button",{name:/Estimate Flex/}).click();
  await explorer.getByLabel("Prepaid Flex package").selectOption("100000");
  await expect(explorer.getByTestId("candidate-total")).toHaveText("$12.50");
  await expect(explorer.getByLabel("Prepaid Flex package").locator("option")).toHaveText([
    "25,000 credits · $5.00", "100,000 credits · $12.50", "250,000 credits · $24.50", "1,000,000 credits · $62.00"
  ]);
  await explorer.getByRole("button",{name:/Estimate Team/}).click();
  await explorer.getByLabel("Destinations per outbound event").fill("1");
  await explorer.getByLabel("Accepted inbound notifications per period").fill("0");
  await explorer.getByLabel("Outbound events per period (including manual replays)").fill("5000000");
  await expect(explorer.getByTestId("candidate-total")).toHaveText("$177.50");
  await explorer.getByLabel("Outbound events per period (including manual replays)").fill("10000000");
  await expect(explorer.getByTestId("candidate-total")).toHaveText("$277.50");
  expect(await main.getByText("Flex bundle equivalent",{exact:true}).locator("..").innerText()).toBe(legacyTotal);
  await expect(explorer.getByRole("button",{name:/buy|checkout|purchase|pay now|subscribe/i})).toHaveCount(0);
  expect(requests.slice(before).filter(path=>/\/api\/.*(?:billing|checkout|quote|payment)/i.test(path))).toEqual([]);
});

test("home and comparison expose only a planning link to Custom", async ({page}) => {
  await isolated(page);
  await page.goto("/");
  const card=page.locator("#pricing").getByTestId("custom-plan-proposal");
  await expect(card).toContainText("Proposal");
  await card.getByRole("link",{name:"Estimate Custom"}).click();
  await expect(page).toHaveURL(/\/pricing#custom-planning$/);
  await expect(page.getByTestId("candidate-total")).toHaveText("$100.00");
  await page.goto("/compare");
  await expect(page.getByRole("link",{name:"proposed Custom capacity estimate"})).toHaveAttribute("href","/pricing#custom-planning");
});

for (const theme of ["light", "dark"] as const) {
  test(`Custom preview retains public styling, focus and containment at desktop/mobile in ${theme}`, async ({page}) => {
    await isolated(page);
    await page.emulateMedia({colorScheme:theme,reducedMotion:"reduce"});
    for (const width of [1366, 390, 320]) {
      await page.setViewportSize({width,height:850});
      await page.goto("/pricing");
      const card = page.getByTestId("custom-plan-proposal");
      const explorer = page.getByTestId("candidate-pricing-explorer");
      await expect(card.getByRole("heading",{name:"Custom",exact:true})).toBeVisible();
      expect(await contrast(card.getByRole("heading",{name:"Custom",exact:true}))).toBeGreaterThanOrEqual(4.5);
      expect(await contrast(explorer.getByTestId("candidate-total"))).toBeGreaterThanOrEqual(4.5);
      expect(await contrast(explorer.getByText("Non-payable proposal",{exact:true}))).toBeGreaterThanOrEqual(4.5);
      await noHorizontalOverflow(page,card);
      await noHorizontalOverflow(page,explorer);
      expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width+2);
      await explorer.getByRole("button",{name:/Estimate Custom/}).focus();
      await expect(explorer.getByRole("button",{name:/Estimate Custom/})).toBeFocused();
      if (width === 1366 || width === 320) {
        await page.getByRole("region",{name:"Pricing plans"}).screenshot({path:`test-results/public-source-design/custom-public-${theme}-${width}-plans.png`,animations:"disabled"});
        await explorer.screenshot({path:`test-results/public-source-design/custom-public-${theme}-${width}-estimator.png`,animations:"disabled"});
      }
    }
  });
}

for (const width of [1366, 390]) {
  test(`guarded disconnected Billing & Quota preserves existing plans while Custom stays non-payable at ${width}px`, async ({page,context}) => {
    const requests=await isolated(page);
    await context.addCookies([{name:"hookstride_web_session",value:signedSessionCookie(),url:site,httpOnly:true}]);
    await page.setViewportSize({width,height:800});
    await page.goto("/dashboard");
    if(width<768) await page.getByRole("button",{name:"Open navigation menu"}).click();
    await page.locator("nav").getByRole("button",{name:/^Billing & Quota/}).click();
    const card=page.getByTestId("custom-plan-proposal");
    const explorer=page.getByTestId("candidate-pricing-explorer");
    await expect(card).toContainText("$100.00");
    await expect(card).toContainText("Not available for purchase");
    await expect(page.getByRole("button",{name:"Switch to Free",exact:true})).toBeVisible();
    const originalCurrentPlan=page.locator('[aria-label="Billing plans"]').getByText("Current Plan",{exact:true}).first();
    await expect(originalCurrentPlan).toBeVisible();
    const originalPlanText=await originalCurrentPlan.locator("../../..").innerText();
    const before=requests.length;
    await card.getByRole("link",{name:"Estimate Custom"}).click();
    await expect(page).toHaveURL(/\/dashboard#custom-planning$/);
    await expect(explorer.getByLabel("Retention days",{exact:true})).toHaveValue("90");
    await explorer.getByLabel("Retention days",{exact:true}).fill("7");
    await expect(explorer.getByTestId("candidate-total")).toHaveText("$100.00");
    await explorer.getByLabel("Retention days",{exact:true}).fill("6");
    await expect(explorer.getByRole("alert")).toContainText("whole days");
    await explorer.getByRole("button",{name:"Load Custom example"}).click();
    await expect(explorer.getByTestId("candidate-total")).toHaveText("$212.50");
    await explorer.getByRole("button",{name:/Estimate Free/}).click();
    await expect(explorer.getByRole("alert")).toContainText("Free");
    expect(await originalCurrentPlan.locator("../../..").innerText()).toBe(originalPlanText);
    await expect(page.getByRole("button",{name:"Switch to Custom",exact:true})).toHaveCount(0);
    await expect(explorer.getByRole("button",{name:/checkout|purchase|pay now|subscribe/i})).toHaveCount(0);
    await noHorizontalOverflow(page,card);
    await noHorizontalOverflow(page,explorer);
    await page.locator('[aria-label="Billing plans"]').screenshot({path:`test-results/public-source-design/custom-dashboard-${width}-plans.png`,animations:"disabled"});
    await explorer.getByRole("button",{name:"Load Custom example"}).click();
    await explorer.screenshot({path:`test-results/public-source-design/custom-dashboard-${width}-estimator.png`,animations:"disabled"});
    expect(requests.slice(before).filter(path=>/\/api\/.*(?:billing|checkout|quote|payment)/i.test(path))).toEqual([]);
  });
}
