import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test, type BrowserContext } from "@playwright/test";

const project = "11111111-1111-4111-8111-111111111111";
const workspace = "22222222-2222-4222-8222-222222222222";
const site = "http://127.0.0.1:3213";
const path = "/api/dashboard/allowance?" + new URLSearchParams({project,workspace});

async function signIn(context: BrowserContext, scenario: string) {
  const token="whrctl_fixture_workspace_allowance_"+scenario+"_"+randomBytes(8).toString("hex");
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv=randomBytes(12);
  const cipher=createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const data=Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt:Date.now()+600_000})),cipher.final()]);
  await context.addCookies([{name:"hookstride_web_session",
    value:Buffer.concat([iv,cipher.getAuthTag(),data]).toString("base64url"),url:site,httpOnly:true}]);
}

test("actual signed BFF accepts only exact workspace and project allowance", async ({context,page})=>{
  expect((await page.request.get(path)).status()).toBe(401);
  await signIn(context,"live");
  const valid=await page.request.get(path);
  expect(valid.status()).toBe(200);
  expect(valid.headers()["cache-control"]).toBe("private, no-store");
  const receipt=await valid.json();
  expect(receipt).toMatchObject({project,workspace,environment:"production",allowance:{workspace_allowance_live:true}});
  expect(receipt.allowance.team_periods[0].used).toBe(17);
  const other="33333333-3333-4333-8333-333333333333";
  expect((await page.request.get("/api/dashboard/allowance?project="+project+"&workspace="+other)).status()).toBe(503);
  expect((await page.request.get("/api/dashboard/allowance?project="+other+"&workspace="+workspace)).status()).toBe(404);
  expect((await page.request.get(path+"&project="+project)).status()).toBe(400);
});

test("mounted dashboard polls only scoped quota and shows committed use within one polling interval", async ({context,page})=>{
  await signIn(context,"live");
  const quotaReads:string[]=[], broadReads:string[]=[];
  page.on("request",request=>{
    const url=new URL(request.url());
    if(url.pathname==="/api/dashboard/allowance")quotaReads.push(url.href);
    if(url.pathname==="/api/dashboard/live")broadReads.push(url.href);
  });
  await page.goto("/dashboard?mode=production&section=account");
  await expect(page.getByTestId("account-usage")).toHaveText("17 used",{timeout:15000});
  const broadAtFirst=broadReads.length;
  await expect(page.getByTestId("account-usage")).toHaveText("18 used",{timeout:15000});
  expect(quotaReads.length).toBeGreaterThanOrEqual(2);
  expect(broadReads.length).toBe(broadAtFirst);
  expect(quotaReads.every(url=>new URL(url).searchParams.get("project")===project&&
    new URL(url).searchParams.get("workspace")===workspace)).toBe(true);
  await page.getByRole("button",{name:"Testing",exact:true}).click();
  await expect(page.getByTestId("account-usage")).not.toHaveText("18 used");
});

test("mounted dashboard identifies stale usage instead of pretending it is current",async({context,page})=>{
  await signIn(context,"stale");
  await page.goto("/dashboard?mode=production&section=account");
  await expect(page.getByTestId("account-usage")).toHaveText("17 used",{timeout:15000});
  await expect(page.getByText(/Usage updating.*Last checked/)).toBeVisible({timeout:15000});
  await expect(page.getByTestId("account-usage")).toHaveText("17 used");
  await expect(page.locator("aside time")).not.toHaveAttribute("datetime","2026-12-28T20:45:00Z");
  await expect(page.locator("aside time")).toContainText("UTC");
});

test("mounted dashboard removes previously confirmed allowance on membership denial",async({context,page})=>{
  await signIn(context,"deny");
  await page.goto("/dashboard?mode=production&section=account");
  await expect(page.getByTestId("account-usage")).toHaveText("17 used",{timeout:15000});
  await expect(page.getByText("Usage data unavailable",{exact:true})).toBeVisible({timeout:15000});
  await expect(page.getByTestId("account-usage")).toHaveCount(0);
});

test("Flex shows actual credits including escrow, not the isolated source reserve",async({context,page})=>{
  await signIn(context,"flex");
  await page.goto("/dashboard?mode=production&section=account");
  const balance=page.locator("aside").getByText("Flex credits remaining",{exact:true}).locator("..").locator("span").last();
  await expect(balance).toHaveText("83",{timeout:15000});
  await expect(balance).toHaveText("82",{timeout:15000});
});

test("delivery dashboard uses the same fast quota without restarting delivery resources",async({context,page})=>{
  await signIn(context,"live");
  const broadReads:string[]=[];
  page.on("request",request=>{
    const url=new URL(request.url());
    if(url.pathname==="/api/dashboard/live")broadReads.push(url.href);
  });
  await page.goto("/dashboard?mode=production&section=test-studio");
  await expect(page.getByTestId("account-usage")).toHaveText("17 used",{timeout:20000});
  const atFirst=broadReads.length;
  await expect(page.getByTestId("account-usage")).toHaveText("18 used",{timeout:15000});
  expect(broadReads.length).toBe(atFirst);
});


test("a persisted dashboard page revalidates its session and resumes fresh quota",async({context,page})=>{
  await signIn(context,"live");
  let inventoryReads=0;
  page.on("request",request=>{
    const url=new URL(request.url());
    if(url.pathname==="/api/dashboard/live"&&!url.search)inventoryReads++;
  });
  await page.goto("/dashboard?mode=production&section=account");
  await expect(page.getByTestId("account-usage")).toHaveText("17 used",{timeout:15000});
  const previousInventory=inventoryReads;
  const navigation=page.waitForEvent("framenavigated",{predicate:frame=>frame===page.mainFrame()});
  await page.evaluate(()=>{
    window.dispatchEvent(new PageTransitionEvent("pagehide",{persisted:true}));
    window.dispatchEvent(new PageTransitionEvent("pageshow",{persisted:true}));
  });
  await navigation;
  await expect(page.getByTestId("account-usage")).toHaveText("18 used",{timeout:20000});
  expect(inventoryReads).toBeGreaterThan(previousInventory);
});

test("legacy identity never negotiates a fresh durable quota receipt",async({context,page})=>{
  await signIn(context,"legacy");
  let narrowReads=0;
  page.on("request",request=>{if(new URL(request.url()).pathname==="/api/dashboard/allowance")narrowReads++;});
  await page.goto("/dashboard?mode=production&section=account");
  await expect(page.getByText("Usage data unavailable",{exact:true})).toBeVisible({timeout:15000});
  expect(narrowReads).toBe(0);
  await page.getByRole("button",{name:"Test Webhook Studio"}).click();
  await expect(page.getByTestId("account-usage")).toHaveText("12 used",{timeout:15000});
  expect(narrowReads).toBe(0);
});

test("billing keeps production list prices and live Flex balance when quotes are unavailable", async ({ context, page }) => {
  await signIn(context, "flex");
  const billing = "/api/control/projects/" + project + "/billing";
  await page.route("**" + billing, route => route.fulfill({ json: {
    subscription: { plan_code: "flex", status: "active", provider: "direct", flex_credits: 40 },
    plans: {
      flex: { currency: "GHS", amount_major: 30, credits_per_purchase: 10000, description: "Legacy Flex" },
      team: { currency: "GHS", amount_major: 99, monthly_event_quota: 100000, description: "Legacy Team" },
    },
    records: [], plan_quote_verification: true,
    usd_list_catalog: {
      schema_version: 2, currency: "USD", settlement_currency: "GHS",
      free: { monthly_event_quota: 50000 },
      team: { amount_minor: 3500, monthly_event_quota: 250000, period_days: 30 },
      flex_packs: [[25000, 500], [100000, 1250], [250000, 2450], [1000000, 6200]]
        .map(([credits_per_purchase, amount_minor]) => ({ credits_per_purchase, amount_minor })),
    },
  } }));
  await page.route("**" + billing + "/usd-quote", route => route.fulfill({ status: 503, json: {} }));
  await page.goto("/dashboard?mode=production&section=billing");
  const grid = page.getByTestId("billing-plan-grid");
  await expect(grid).toContainText("25,000 event credits", { timeout: 15000 });
  await expect(grid).toContainText("250,000 events / period");
  await expect(grid).toContainText("USD 35.00");
  await expect(grid).toContainText("USD 5.00");
  await expect(grid).not.toContainText("Legacy");
  await expect(page.getByText("82 credits", { exact: true }).first()).toBeVisible({ timeout: 15000 });
});
