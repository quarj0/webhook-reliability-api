import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";

const site = "http://127.0.0.1:3213";
const workspaceId = "22222222-2222-2222-2222-222222222222";
const firstId = "11111111-1111-1111-1111-111111111111";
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

async function mountAlerts(page: Page, role = "owner") {
  await page.route("**/api/dashboard/live**", route => {
    if (new URL(route.request().url()).searchParams.has("section")) return route.fulfill({json:{}});
    return route.fulfill({json:{
      user:{id:12,email:"fixture@example.invalid"},
      memberships:[{account_id:workspaceId,account_name:"Isolated alert workspace",role}],
      projects:[{id:firstId,name:"Scoped alerts project",slug:"scoped-alerts-project",account_id:workspaceId,role,is_active:true,environment:"production"}],
    }});
  });
}

function alertReceipt(enabled: boolean) {
  return {
    enabled,recipient_email:"fixture@example.invalid",recipient_policy:"verified_workspace_owner_only",
    alerts_per_hour:1,max_alerts_per_hour:1,pending_last_24h:3,suppressed_last_24h:7,
    alert_entitlements:{tier:"free",max_alerts_per_hour:1,recovery:false,recovery_available:false,channels:["email"],settings_enabled:enabled},
  };
}

test("signed Alerts persists the backend-confirmed switch, reports unavailable history and reads real mutes", async ({page,context})=>{
  await dashboardSession(context);
  await mountAlerts(page);
  const reads:string[]=[];
  const changes:unknown[]=[];
  await page.route("**/api/projects/**",async route=>{
    const req=route.request(), path=new URL(req.url()).pathname;
    expect(path.startsWith("/api/projects/"+firstId+"/")).toBe(true);
    if(req.method()!=="GET"){
      expect(path).toBe("/api/projects/"+firstId+"/alerts");
      expect(req.method()).toBe("PUT");
      changes.push(req.postDataJSON());
      return route.fulfill({json:alertReceipt(true)});
    }
    reads.push(path);
    if(path.endsWith("/alerts"))return route.fulfill({json:alertReceipt(false)});
    if(path.endsWith("/mutes"))return route.fulfill({json:{results:[],next_before:null}});
    return route.fulfill({status:path.endsWith("/activity")?503:404,json:{}});
  });
  await page.goto("/dashboard?mode=production&section=alerts");
  const region=page.getByRole("region",{name:"Production alert settings"});
  const enabled=region.getByRole("switch",{name:"Failure alerts"});
  await expect(enabled).toHaveAttribute("aria-checked","false");
  await expect(region.getByText("Included alerts: 1 per UTC hour.")).toBeVisible();
  await enabled.click();
  await expect(enabled).toHaveAttribute("aria-checked","true");
  await expect(region.getByRole("link",{name:"See plans"})).toHaveAttribute("href","/dashboard?mode=production&section=billing");
  await region.getByRole("button",{name:"Activity",exact:true}).click();
  await expect(region.getByText("Notification history is unavailable.")).toBeVisible();
  await region.getByRole("button",{name:"Muted issues",exact:true}).click();
  await expect(region.getByText("No ignored or snoozed issues.")).toBeVisible();
  await region.getByRole("button",{name:"Settings",exact:true}).click();
  await expect(enabled).toHaveAttribute("aria-checked","true");
  expect(changes).toEqual([{enabled:true}]);
  expect(reads).toHaveLength(5);
});

test("viewer and Testing do not load or modify Production alert settings",async ({page,context})=>{
  await dashboardSession(context);
  await mountAlerts(page,"viewer");
  await page.route("**/api/dashboard/testing**",route=>route.fulfill({status:404,json:{}}));
  const alerts:string[]=[];
  await page.route("**/api/projects/**",route=>{
    alerts.push(route.request().url());
    return route.fulfill({status:404,json:{}});
  });
  await page.goto("/dashboard?mode=production&section=alerts");
  await expect(page.getByText("Only the workspace owner can configure alerts for an available project.")).toBeVisible();
  await expect(page.getByRole("switch",{name:"Failure alerts"})).toHaveCount(0);
  await page.goto("/dashboard?mode=testing&section=alerts");
  await expect(page.getByText(/Testing does not send notifications/)).toBeVisible();
  await expect(page.getByRole("link",{name:"Open Production Alerts"})).toHaveAttribute("href","/dashboard?mode=production&section=alerts");
  expect(alerts).toEqual([]);
});

test("legacy email-only snapshot works but invalid explicit entitlements do not enable controls",async ({page,context})=>{
  await dashboardSession(context);
  await mountAlerts(page);
  let malformed=false;
  let writes=0;
  function legacy(enabled:boolean){
    return {enabled,recipient_email:"fixture@example.invalid",recipient_policy:"verified_workspace_owner_only",
      max_alerts_per_hour:1,pending_last_24h:0,suppressed_last_24h:0,
      ...(malformed?{alert_entitlements:{tier:"arbitrary"}}:{})};
  }
  await page.route("**/api/projects/**",route=>{
    const req=route.request();
    if(new URL(req.url()).pathname!=="/api/projects/"+firstId+"/alerts")return route.fulfill({status:404,json:{}});
    if(req.method()==="GET")return route.fulfill({json:legacy(false)});
    expect(req.method()).toBe("PUT");
    expect(req.postDataJSON()).toEqual({enabled:true});
    writes++;
    return route.fulfill({json:legacy(true)});
  });
  await page.goto("/dashboard?mode=production&section=alerts");
  const toggle=page.getByRole("switch",{name:"Failure alerts"});
  await expect(toggle).toBeEnabled();
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-checked","true");
  await expect(page.getByRole("button",{name:"Send test email"})).toBeEnabled();
  await expect(page.getByRole("link",{name:"See plans"})).toHaveCount(0);
  malformed=true;
  await page.reload();
  await expect(page.getByText("Notification settings unavailable.")).toBeVisible();
  await expect(toggle).toHaveCount(0);
  expect(writes).toBe(1);
});
