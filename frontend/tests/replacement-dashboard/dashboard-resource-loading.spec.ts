import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";

const site = "http://127.0.0.1:3213";
const workspaceId = "22222222-2222-2222-2222-222222222222";
const production = "11111111-1111-1111-1111-111111111111";
const testing = "33333333-3333-3333-3333-333333333333";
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



const second="44444444-4444-4444-4444-444444444444";
const firstDestination="55555555-5555-5555-5555-555555555555";
const secondDestination="66666666-6666-6666-6666-666666666666";
const identity={user:{id:"70ab5928-40d4-4d30-8f20-9f75851fc912",public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"matrix@example.invalid"},
  memberships:[{account_id:workspaceId,account_name:"Resource fixture workspace",role:"owner"}],capabilities:{}};
const project=(id:string,name:string,environment="production")=>({
  id,name,slug:name.toLowerCase().replaceAll(" ","-"),environment,account_id:workspaceId,role:"owner",is_active:true,
});
const usage={allowance:{effective_plan:"free",event_quota:50000,events_remaining:49950,allowance_window:"calendar_month",workspace_monthly_events:17}};
const overview={usage,metrics:{events:{total:17,terminal_success_rate:100}}};
const receiver=(id:string,name:string)=>({id,name,url:"https://receiver.example.invalid",is_active:true});
const receipt=(id:string,name:string)=>({results:[receiver(id,name)],hasNext:false,count:1,capabilities:{}});
function hold() { let release=()=>{}; const pending=new Promise<void>(resolve=>{release=resolve;}); return {pending,release}; }

async function navigate(page:Page,name:RegExp,mobile=false) {
  if(mobile)await page.getByRole("button",{name:"Open navigation menu",exact:true}).click();
  await page.locator("aside nav").getByRole("button",{name}).click();
}

test("slow destinations no longer stop overview or fan out unrelated requests; late project data is discarded", async ({page,context})=>{
  await dashboardSession(context);
  const slow=hold(), late=hold(), oldResponseFinished=hold(), activeReads:string[]=[];
  let firstRequests=0;
  await page.route("**/api/dashboard/delivery-stream**",route=>route.fulfill({status:204}));
  await page.route("**/api/dashboard/live**", async route=>{
    const query=new URL(route.request().url()).searchParams, part=query.get("section"), selected=query.get("project");
    if(!part)return route.fulfill({json:{...identity,projects:[project(production,"Old project"),project(second,"New project")]}});
    activeReads.push(part+":"+selected);
    if(part==="overview")return route.fulfill({json:overview});
    if(part==="logs")return route.fulfill({json:{results:[],count:0,hasNext:false}});
    if(part==="destinations"){
      if(selected===production){
        const first=++firstRequests===1;
        await (first?slow:late).pending;
        try {
          await route.fulfill({json:receipt(firstDestination,"Old receiver")});
        } catch {
          // Switching project may cancel this already obsolete browser request.
        } finally {
          if(first)oldResponseFinished.release();
        }
        return;
      }
      return route.fulfill({json:receipt(secondDestination,"New receiver")});
    }
    return route.fulfill({json:{}});
  });
  try {
    await page.goto("/dashboard?mode=production&section=overview");
    await expect.poll(()=>firstRequests).toBe(1);
    await expect(page.getByText("Total Accepted (24h)",{exact:true})).toBeVisible();
    await expect(page.getByText("17",{exact:true})).toBeVisible();
    await expect(page.getByRole("status",{name:"Loading destinations",exact:true})).toBeVisible();
    await expect(page.getByText(/No destination endpoints registered/)).toHaveCount(0);
    expect(activeReads).not.toContain("sources:"+production);
    expect(activeReads).not.toContain("replay-capabilities:"+production);
    await page.evaluate(()=>{document.documentElement.dataset.perfFixture="same document";});
    await navigate(page,/^Destinations/);
    await expect(page.getByRole("status",{name:"Loading destinations",exact:true})).toBeVisible();
    await page.locator("aside select").selectOption(second);
    await expect(page.getByRole("heading",{name:"New receiver",exact:true})).toBeVisible();
    slow.release();
    late.release();
    await oldResponseFinished.pending;
    await expect(page.getByRole("heading",{name:"New receiver",exact:true})).toBeVisible();
    await expect(page.getByRole("heading",{name:"Old receiver",exact:true})).toHaveCount(0);
    await expect(page.locator("html")).toHaveAttribute("data-perf-fixture","same document");
    await expect(page).toHaveURL(site+"/dashboard?mode=production&section=destinations");
  } finally {slow.release();late.release();}
});

test("account and billing panels do not eagerly fetch delivery inventories", async ({page,context})=>{
  await dashboardSession(context);
  const reads:string[]=[];
  await page.route("**/api/dashboard/live**", route=>{
    const part=new URL(route.request().url()).searchParams.get("section");
    if(part){reads.push(part);return route.fulfill({json:part==="billing"?usage:{}});}
    return route.fulfill({json:{...identity,projects:[project(production,"Scoped project")]}});
  });
  await page.route("**/api/dashboard/account?**",route=>route.fulfill({
    json:{user:identity.user,session_page:{sessions:[],has_more:false,next_page:null},capabilities:{profile:true,deletion:false}},
  }));
  await page.route("**/api/control/projects/**/billing",route=>route.fulfill({status:503,json:{}}));
  await page.goto("/dashboard?mode=production&section=account");
  await expect(page.getByRole("heading",{name:"Personal Profile",exact:true})).toBeVisible();
  await navigate(page,/^Billing & Quota/);
  await expect(page.getByText(/Payment history and offers are temporarily unavailable/)).toBeVisible();
  await expect(page.getByTestId("account-usage")).toHaveText("17 used");
  expect(reads).toEqual(["billing"]);
});

test("Testing on a phone avoids a burst on unavailable pages and reuses the exact sandbox inventory", async ({page,context})=>{
  await page.setViewportSize({width:390,height:844});
  await dashboardSession(context);
  let productionReads=0, inventoryReads=0;
  await page.route("**/api/dashboard/live**",route=>{productionReads++;return route.fulfill({status:503,json:{}});});
  await page.route("**/api/dashboard/testing**",route=>{
    const url=new URL(route.request().url()),part=url.searchParams.get("section");
    if(part==="workspaces")return route.fulfill({json:{...identity,projects:[]}});
    if(part==="resources"){
      expect(url.searchParams.get("workspace")).toBe(workspaceId);
      expect(url.searchParams.get("project")).toBe(testing);
      inventoryReads++;
      return route.fulfill({json:{account_id:workspaceId,project_id:testing,environment:"testing",
        providers:["custom"],key_scopes:["events:read"],can_manage:true,can_manage_keys:true,
        sources:[],routes:[],keys:[],destinations:[{...receiver(firstDestination,"Sandbox receiver"),project_id:testing,
          environment:"testing",updated_at:new Date().toISOString(),signing_protocol:"legacy"}]}});
    }
    if(part==="simulations")return route.fulfill({json:{results:[],next_after:null}});
    return route.fulfill({json:{projects:[project(testing,"Sandbox project","testing")],limit:2}});
  });
  await page.goto("/dashboard?mode=testing&section=portal");
  await expect(page.getByText("This feature is unavailable in Testing.",{exact:true})).toBeVisible();
  expect(inventoryReads).toBe(0);
  await navigate(page,/^Destinations/,true);
  await expect(page.getByRole("heading",{name:"Sandbox receiver",exact:true})).toBeVisible();
  await navigate(page,/^Inbound Sources/,true);
  await navigate(page,/^Destinations/,true);
  await expect(page.getByRole("heading",{name:"Sandbox receiver",exact:true})).toBeVisible();
  expect(inventoryReads).toBe(1);
  expect(productionReads).toBe(0);
});

for (const deniedStatus of [403, 410]) test(`Testing inventory ${deniedStatus} does not run the legacy simulator`, async ({page,context})=>{
  await dashboardSession(context);
  const legacySimulations:string[]=[];
  await page.route("**/api/dashboard/testing**",route=>{
    const url=new URL(route.request().url()),part=url.searchParams.get("section");
    if(part==="workspaces")return route.fulfill({json:{...identity,projects:[]}});
    if(url.pathname.endsWith("/resources"))return route.fulfill({status:deniedStatus,json:{detail:"Denied."}});
    if(part==="simulations")legacySimulations.push(url.href);
    return route.fulfill({json:{projects:[project(testing,"Denied sandbox","testing")],limit:2}});
  });
  await page.goto("/dashboard?mode=testing&section=test-studio");
  await expect(page.getByText("Testing resources could not be refreshed.",{exact:false})).toBeVisible();
  await expect(page.getByRole("button",{name:/Record simulation|Dispatch signed simulation/})).toHaveCount(0);
  expect(legacySimulations).toEqual([]);
});


test("authenticated legacy account can read quota and destinations without durable actor", async ({page,context})=>{
  await dashboardSession(context);
  const reads:string[]=[];
  await page.route("**/api/dashboard/live**", route=>{
    const part=new URL(route.request().url()).searchParams.get("section");
    if(!part)return route.fulfill({json:{...identity,user:{id:null,public_id:null,email:"matrix@example.invalid"},projects:[project(production,"Scoped project")]}});
    reads.push(part);
    if(part==="billing")return route.fulfill({json:usage});
    if(part==="destinations")return route.fulfill({json:{...receipt(firstDestination,"Authorized receiver"),results:[{...receiver(firstDestination,"Authorized receiver"),transport:"http"}],capabilities:{testStudio:true}}});
    return route.fulfill({json:{}});
  });
  await page.goto("/dashboard?mode=production&section=test-studio");
  await expect(page.getByRole("combobox",{name:"Target Destination"})).toBeVisible();
  await page.getByRole("combobox",{name:"Target Destination"}).selectOption(firstDestination);
  await expect(page.getByRole("button",{name:"Dispatch Signed Test Event"})).toBeDisabled();
  await expect(page.getByText(/verified account identifier is not available/)).toBeVisible();
  await expect(page.getByTestId("account-usage")).toHaveText("17 used");
  expect(reads).toContain("billing");
  expect(reads).toContain("destinations");
});


test("API key inventory distinguishes pending read from confirmed empty", async ({page,context})=>{
  await dashboardSession(context);
  const delayed=hold();
  await page.route("**/api/dashboard/live**",async route=>{
    const part=new URL(route.request().url()).searchParams.get("section");
    if(!part)return route.fulfill({json:{...identity,projects:[project(production,"Scoped project")]}});
    if(part==="security"){await delayed.pending;return route.fulfill({json:{keys:[],canManage:true,create:true}});}
    if(part==="billing")return route.fulfill({json:usage});
    return route.fulfill({json:{}});
  });
  try {
    await page.goto("/dashboard?mode=production&section=security");
    await expect(page.getByRole("heading",{name:"Scoped Project API Keys",exact:true})).toBeVisible();
    await expect(page.getByText("Loading API keys…",{exact:true})).toBeVisible();
    await expect(page.getByText("No API keys in this environment yet.",{exact:true})).toHaveCount(0);
    delayed.release();
    await expect(page.getByText("No API keys in this environment yet.",{exact:true})).toBeVisible();
  } finally {delayed.release();}
});


test("verified profile metadata appears while account sessions load, and clears on denial", async ({page,context})=>{
  await dashboardSession(context);
  const delayed=hold();
  const verified={...identity.user,date_joined:"2026-11-01T10:00:00Z",authentication_method:"google"};
  await page.route("**/api/dashboard/live**",route=>{
    const part=new URL(route.request().url()).searchParams.get("section");
    if(!part)return route.fulfill({json:{...identity,user:verified,projects:[]}});
    return route.fulfill({json:{}});
  });
  await page.route("**/api/dashboard/account?**",async route=>{
    await delayed.pending;
    return route.fulfill({status:403,json:{detail:"Account access unavailable."}});
  });
  try {
    await page.goto("/dashboard?mode=production&section=account");
    await expect(page.getByText("Google OAuth",{exact:true})).toBeVisible();
    await expect(page.getByText("1 Nov 2026",{exact:true})).toBeVisible();
    await expect(page.getByText("Loading account sessions…",{exact:true})).toBeVisible();
    await expect(page.getByText("No active login sessions.",{exact:true})).toHaveCount(0);
    delayed.release();
    await expect(page.getByText("Account access unavailable.",{exact:false})).toBeVisible();
    await expect(page.getByText("Google OAuth",{exact:true})).toHaveCount(0);
    await expect(page.getByText("1 Nov 2026",{exact:true})).toHaveCount(0);
  } finally {delayed.release();}
});


test("conflicting opaque account receipts discard old profile and session data", async ({page,context})=>{
  await dashboardSession(context);
  const inventoryUser={...identity.user,email:"first@example.invalid",first_name:"First",last_name:"Account",date_joined:"2026-11-01T10:00:00Z",authentication_method:"google"};
  const foreignId="10000000-0000-4000-8000-000000000003";
  const conflictingUser={id:foreignId,public_id:foreignId,email:"other@example.invalid",first_name:"Other",last_name:"Account",date_joined:"2026-12-01T10:00:00Z",authentication_method:"email_code"};
  let accountReads=0;
  await page.route("**/api/dashboard/live**",route=>{
    const part=new URL(route.request().url()).searchParams.get("section");
    return route.fulfill({json:part?{}:{...identity,user:inventoryUser,projects:[]}});
  });
  await page.route("**/api/dashboard/account?**",route=>{
    accountReads++;
    return route.fulfill({json:{user:conflictingUser,session_page:{sessions:[{
      id:"55555555-5555-5555-5555-555555555555",device:"Other actor device",ip:null,last_active:null,current:true,
    }],has_more:false,next_page:null},capabilities:{profile:true,deletion:true,emailChange:true}}});
  });
  await page.goto("/dashboard?mode=production&section=account");
  await expect(page.getByText("Account identity changed. Refresh to verify this session.",{exact:false})).toBeVisible();
  await expect(page.getByText(foreignId,{exact:true})).toHaveCount(0);
  await expect(page.getByText("Other actor device",{exact:true})).toHaveCount(0);
  await expect(page.getByText("Google OAuth",{exact:true})).toHaveCount(0);
  await expect(page.getByRole("button",{name:"Save",exact:true})).toBeDisabled();
  expect(accountReads).toBe(2);
});


test("pagination actor change discards old and page-two sessions before fresh account page", async ({page,context})=>{
  await dashboardSession(context);
  const firstUser={...identity.user,first_name:"First",last_name:"Account"};
  const otherId="10000000-0000-4000-8000-000000000003";
  const nextUser={id:otherId,public_id:otherId,email:"other@example.invalid",first_name:"Other",last_name:"Account"};
  const delayed=hold();
  let switched=false, pageOneReads=0;
  const session=(id:string,device:string)=>({id,device,current:true,ip:null,last_active:null});
  const response=(user:typeof firstUser,sessions:ReturnType<typeof session>[],more:boolean)=>({
    user,session_page:{sessions,has_more:more,next_page:more?2:null},capabilities:{profile:true,deletion:true},
  });
  await page.route("**/api/dashboard/live**",route=>{
    const part=new URL(route.request().url()).searchParams.get("section");
    return route.fulfill({json:part?{}:{...identity,user:switched?nextUser:firstUser,projects:[]}});
  });
  await page.route("**/api/dashboard/testing**",route=>{
    const section=new URL(route.request().url()).searchParams.get("section");
    return route.fulfill({json:section==="workspaces"?{...identity,user:nextUser,projects:[]}:{projects:[],limit:1}});
  });
  await page.route("**/api/dashboard/account?**",async route=>{
    const number=new URL(route.request().url()).searchParams.get("page");
    if(number==="2"){
      switched=true;
      return route.fulfill({json:response(nextUser,[session("66666666-6666-6666-6666-666666666666","Other actor page two")],false)});
    }
    if(++pageOneReads===1)return route.fulfill({json:response(firstUser,[session("55555555-5555-5555-5555-555555555555","First actor device")],true)});
    await delayed.pending;
    return route.fulfill({json:response(nextUser,[session("77777777-7777-7777-7777-777777777777","Other actor first page")],false)});
  });
  try {
    await page.goto("/dashboard?mode=production&section=account");
    await expect(page.getByText("First actor device",{exact:true})).toBeVisible();
    await page.getByRole("button",{name:"Load more"}).click();
    await expect.poll(()=>pageOneReads).toBeGreaterThan(1);
    await page.locator("aside").getByRole("button",{name:"Testing",exact:true}).click();
    await expect(page.getByText("Loading account sessions…",{exact:true})).toBeVisible();
    await expect(page.getByText("First actor device",{exact:true})).toHaveCount(0);
    await expect(page.getByText("Other actor page two",{exact:true})).toHaveCount(0);
    await expect(page.getByRole("button",{name:"Save",exact:true})).toBeDisabled();
    delayed.release();
    await expect(page.getByText("Other actor first page",{exact:true})).toBeVisible();
    await expect(page.getByText(otherId,{exact:true})).toBeVisible();
    await expect(page.getByText("First actor device",{exact:true})).toHaveCount(0);
    await expect(page.getByText("Other actor page two",{exact:true})).toHaveCount(0);
  } finally {delayed.release();}
});
