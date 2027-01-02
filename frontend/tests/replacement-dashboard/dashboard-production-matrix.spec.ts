import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test, type BrowserContext } from "@playwright/test";

const site = "http://127.0.0.1:3213";
const workspaceId = "22222222-2222-2222-2222-222222222222";
const production = "11111111-1111-1111-1111-111111111111";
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


const sections = {
  overview:"Delivery Overview & Telemetry",
  logs:"Delivery Inspector",
  dlq:"Dead Letter Queue & Auto-Replay Recovery",
  "test-studio":"Interactive Test Webhook Studio",
  sources:"Inbound Webhook Sources",
  destinations:"Outbound Destinations & Auto-Replay Policies",
  routing:"Conditional Routing & Payload Transforms",
  portal:"Customer-Facing Webhook Portal",
  alerts:"Failure Alerts & Notification Channels",
  support:"AI Troubleshooting & Support",
  projects:"Project Management & Provisioning",
  workspace:"Workspace Settings & Collaborators",
  security:"Scoped API Keys, MFA & Platform Security",
  billing:"Billing, Prepaid Credits & Plan Quota",
  account:"Personal Account, Email & Deletion",
};

for (const screen of [{name:"desktop",width:1366,height:768},{name:"small phone",width:390,height:844}]) {
  test("signed Production dashboard scope matrix, "+screen.name, async ({page,context}) => {
    test.setTimeout(300_000);
    await page.setViewportSize({width:screen.width,height:screen.height});
    await dashboardSession(context);
    const requests:string[]=[];
    const scopeErrors:string[]=[];
    const pageErrors:string[]=[];
    const identity={user:{id:"70ab5928-40d4-4d30-8f20-9f75851fc912",public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"matrix@example.invalid",first_name:"Mode",last_name:"Fixture"},
      memberships:[{account_id:workspaceId,account_name:"Matrix fixture workspace",role:"owner"}],capabilities:{}};
    const prod={id:production,name:"Production fixture",slug:"matrix-production",role:"owner",account_id:workspaceId,environment:"production",is_active:true};
    const common={allowance_type:"monthly",effective_plan:"free",event_quota:50000,events_remaining:49000,flex_credits_remaining:0};
    page.on("pageerror", error=>pageErrors.push(error.message));
    await context.route("**/api/**",route=>{
      const req=route.request(),url=new URL(req.url()),path=url.pathname,section=url.searchParams.get("section");
      requests.push(path+url.search);
      if (req.method()!=="GET") {
        scopeErrors.push("Unexpected write: "+req.method()+" "+path);
        return route.fulfill({status:405,json:{}});
      }
      if (path==="/api/dashboard/live") {
        if (url.searchParams.has("project") && url.searchParams.get("project")!==production) scopeErrors.push("Wrong Production scope: "+url);
        if (!section) return route.fulfill({json:{...identity,projects:[prod]}});
        if (section==="overview") return route.fulfill({json:{usage:{allowance:common},metrics:null}});
        if (section==="billing") return route.fulfill({json:{allowance:common}});
        if (section==="sources" || section==="routing") return route.fulfill({json:{sources:[],routes:[],capabilities:{}}});
        if (section==="security") return route.fulfill({json:{keys:[],canManage:false}});
        return route.fulfill({json:{results:[],count:0,hasNext:false,capabilities:{}}});
      }
      if (path.startsWith("/api/dashboard/testing")) scopeErrors.push("Unexpected Testing request: "+url);
      const id=path.match(/^\/api\/(?:control\/)?projects\/([^/]+)/)?.[1];
      if (id && id!==production) scopeErrors.push("Wrong direct project scope: "+url);
      if (path==="/api/dashboard/account") return route.fulfill({json:{user:{...identity.user,full_name:"Mode Fixture"},session_page:{sessions:[],has_more:false,next_page:null},capabilities:{profile:true,deletion:false,emailChange:false}}});
      return route.fulfill({status:404,json:{}});
    });
      for (const [section, heading] of Object.entries(sections)) {
        await test.step("production "+section,async ()=>{
          const url="/dashboard?mode=production&section="+section;
          const inventory=page.waitForResponse(response=>
            response.url().endsWith("/api/dashboard/live"),
          );
          const response=await page.goto(url);
          expect(response?.status()).toBe(200);
          await inventory;
          await expect(page.getByRole("heading",{level:1,name:heading,exact:true})).toBeVisible();
          await expect(page.locator("main")).toBeVisible();
          await expect(page.locator("main")).not.toContainText(/Acme Payments Ltd|Primary Order Fulfillment|PREVIEW_FLEX/);
          await expect(page).toHaveURL(site+url);
          const keys=await page.evaluate(()=>Object.keys(localStorage).filter(key=>key.includes("dashboard.preview")));
          expect(keys).toEqual([]);
          const dimensions=await page.evaluate(()=>[document.documentElement.scrollWidth,document.documentElement.clientWidth]);
          expect(dimensions[0]).toBeLessThanOrEqual(dimensions[1]+1);
        });
      }
      await page.reload();
      await expect(page.getByRole("heading",{level:1,name:sections.account,exact:true})).toBeVisible();
      await expect(page).toHaveURL(site+"/dashboard?mode=production&section=account");
    expect(requests.some(url=>url==="/api/dashboard/live")).toBe(true);
    expect(scopeErrors).toEqual([]);
    expect(pageErrors).toEqual([]);
  });
}
