import { expect, test, type Page, type BrowserContext } from "@playwright/test";
import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { planUpgradeRequired, resolvePlanUpgradeContext } from "../../src/components/new-dashboard/plan-upgrade";
import { replayReadinessMessage } from "../../src/lib/dashboard-manual-replay";

const project="11111111-1111-1111-1111-111111111111",workspace="22222222-2222-2222-2222-222222222222",destination="33333333-3333-3333-3333-333333333333";
const stamp={trigger:"successful_delivery",eligible_failure:"receiver_http_5xx",window_hours:48,max_replays_per_event:1,default_enabled:false,available:false,configurable:false,available_triggers:[]};
function session(){
  const iv=randomBytes(12),secret=process.env.HOOKSTRIDE_SESSION_SECRET||"replacement-dashboard-test-only-session-secret-123456789";
  const cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const data=Buffer.concat([cipher.update(JSON.stringify({version:1,token:"whrctl_fixture_not_a_real_token",expiresAt:Date.now()+3600000})),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),data]).toString("base64url");
}
async function navigate(page:Page,name:string,mobile:boolean){
  if(mobile)await page.getByRole("button",{name:"Open navigation menu",exact:true}).click();
  await page.locator("nav").getByRole("button",{name:new RegExp("^"+name.replace(/[.*+?^${}()|[\]\\]/g,"\\$&"))}).click();
}
async function liveFixture(page:Page,context:BrowserContext,options:{plan:"free"|"team";role:"owner"|"viewer";catalog:boolean}){
  await context.addCookies([{name:"hookstride_web_session",value:session(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  let writes=0;
  const eligible=options.plan==="team";
  await page.route("**/api/dashboard/account?*",route=>route.fulfill({status:503,json:{detail:"Unavailable"}}));
  await page.route("**/api/control/workspaces/**",route=>route.fulfill({json:{id:workspace,role:"owner",canInvite:eligible,members:[],invitations:[]}}));
  await page.route("**/api/dashboard/live**",async route=>{
    if(route.request().method()!=="GET"){writes++;return route.fulfill({status:403,json:{detail:"Writes disallowed in this test"}});}
    const section=new URL(route.request().url()).searchParams.get("section");
    if(section==="destinations")return route.fulfill({json:{results:[{id:destination,name:"Upgrade fixture receiver",url:"https://receiver.example.invalid/",is_active:true,auto_replay_available:false,auto_replay_enabled:false}],count:1,hasNext:false,capabilities:{edit:options.role==="owner",create:options.role==="owner"}}});
    if(section==="recovery-settings")return route.fulfill({json:{project,policy:{...stamp,included:eligible,plan_max_replays_per_event:eligible?10:0,destinations:[{id:destination,name:"Upgrade fixture receiver",active:true,enabled:false,effective:false,trigger:"successful_delivery",max_replays_per_event:1}]}}});
    if(section==="replay-capabilities")return route.fulfill({json:{project,capabilities:{runtime:"go",manual_available:false,available:false,included:eligible,max_batch:25}}});
    if(section==="sources")return route.fulfill({json:{sources:[],routes:[],capabilities:{}}});
    if(section==="logs")return route.fulfill({json:{results:[],count:0,hasNext:false}});
    if(section==="overview"||section==="billing")return route.fulfill({json:{usage:{allowance:{effective_plan:options.plan,events_remaining:50000,event_quota:50000}},metrics:null}});
    if(section)return route.fulfill({status:503,json:{detail:"Unavailable"}});
    const allowance={plan:options.plan,active_projects:1,active_project_limit:eligible?10:1,remaining_project_slots:eligible?9:0};
    return route.fulfill({json:{user:{id:12,email:"fixture@example.invalid",first_name:"Fixture"},memberships:[{account_id:workspace,account_name:"Fixture Workspace",role:options.role,can_create_project:eligible&&options.role==="owner",project_allowance:allowance}],projects:[{id:project,account_id:workspace,account_name:"Fixture Workspace",name:"Project",slug:"project",environment:"production",role:options.role,is_active:true,...(options.catalog?{workspace_plan_features:{version:1,plan:options.plan,included:{advanced_recovery:eligible,advanced_analytics:eligible,bulk_replay:eligible,advanced_routing:eligible,payload_transformations:eligible,slack_alerts:eligible,custom_webhook_alerts:eligible}}}:{})}],capabilities:{create:true,deletion:true}}});
  });
  return ()=>writes;
}
test("plan restriction catalog fails closed without mislabeling absent or conflicting data",()=>{
  const free={version:1,plan:"free",included:{advanced_recovery:false,bulk_replay:false,advanced_analytics:false}};
  expect(planUpgradeRequired("advanced_analytics",resolvePlanUpgradeContext(true,false,"free",free))).toBe(true);
  expect(planUpgradeRequired("advanced_analytics",resolvePlanUpgradeContext(true,false,"free",null))).toBe(false);
  expect(planUpgradeRequired("advanced_analytics",resolvePlanUpgradeContext(true,false,"free",null),false)).toBe(true);
  expect(planUpgradeRequired("advanced_analytics",resolvePlanUpgradeContext(true,false,"free",free),true)).toBe(false);
  expect(planUpgradeRequired("advanced_recovery",resolvePlanUpgradeContext(true,false,"team",free))).toBe(false);
  expect(planUpgradeRequired("automatic_replay",resolvePlanUpgradeContext(true,false,"team",null),false)).toBe(false);
  expect(planUpgradeRequired("bulk_replay",resolvePlanUpgradeContext(false,true,"free",null))).toBe(true);
  expect(planUpgradeRequired("bulk_replay",resolvePlanUpgradeContext(false,false,"free",null))).toBe(false);
  expect(planUpgradeRequired("custom_webhook_alerts",resolvePlanUpgradeContext(false,true,"flex",null))).toBe(true);
  expect(planUpgradeRequired("slack_alerts",resolvePlanUpgradeContext(false,true,"flex",null))).toBe(false);
});
for(const width of [1366,390]){
  test(`verified Free Production upgrade notices remain visible and navigable at ${width}px`,async({page,context})=>{
    await page.setViewportSize({width,height:844});
    const writes=await liveFixture(page,context,{plan:"free",role:"owner",catalog:true});
    await page.goto("/dashboard");
    const mobile=width===390;
    await expect(page.getByRole("button",{name:"30d",exact:true})).toBeDisabled();
    await expect(page.locator('[data-plan-upgrade="advanced_analytics"]')).toContainText("Requires Team");
    await navigate(page,"Destinations",mobile);
    await expect(page.getByRole("heading",{name:"Upgrade fixture receiver"})).toBeVisible();
    await expect(page.getByRole("button",{name:/^Auto-Replay:/})).toHaveCount(0);
    const notice=page.locator('[data-plan-upgrade="automatic_replay"]');
    await expect(notice).toContainText("Requires Flex or Team");
    await expect(notice).toContainText("Automatically recover eligible failed deliveries");
    await expect(notice.getByRole("link",{name:"View upgrade options"})).toBeVisible();
    await expect(page.locator('[data-plan-upgrade="advanced_recovery"]')).toContainText("Requires Team");
    await expect(page.locator('[data-plan-upgrade="advanced_recovery"]').getByRole("link")).toHaveCount(0);
    const box=await notice.boundingBox();
    expect(box&&box.x>=0&&box.x+box.width<=width+1).toBeTruthy();
    expect(box!.height).toBeLessThanOrEqual(width===390?120:72);
    await page.getByRole("button",{name:"Register Destination",exact:true}).click();
    const registration=page.getByRole("dialog",{name:"Register Outbound Destination"});
    await expect(registration.getByRole("button",{name:"Plan default"})).toHaveCount(0);
    const registrationNotice=registration.locator('[data-plan-upgrade="automatic_replay"]');
    await expect(registrationNotice).toContainText("Requires Flex or Team");
    await registrationNotice.getByRole("link",{name:"View upgrade options"}).click();
    await expect(registration).toHaveCount(0);
    await expect(page.getByRole("heading",{name:"Billing, Prepaid Credits & Plan Quota"})).toBeVisible();
    await navigate(page,"Destinations",mobile);
    await notice.getByRole("link",{name:"View upgrade options"}).click();
    await expect(page.getByRole("heading",{name:"Billing, Prepaid Credits & Plan Quota"})).toBeVisible();
    await navigate(page,"DLQ & Auto-Replay",mobile);
    await expect(page.locator('[data-plan-upgrade="bulk_replay"]')).toContainText("Requires Flex or Team");
    await expect(page.locator("[data-replay-readiness]")).toContainText("An upgrade is not required to restore it.");
    await expect(page.getByRole("button",{name:/Bulk Replay Failed/})).toBeDisabled();
    await navigate(page,"Workspace & Team",mobile);
    await expect(page.locator('[data-plan-upgrade="team_invitations"]')).toContainText("Requires Flex or Team");
    await expect(page.getByRole("button",{name:"Send Workspace Invite"})).toBeDisabled();
    await navigate(page,"Projects",mobile);
    await expect(page.locator('[data-plan-upgrade="project_capacity"]')).toContainText("current project allowance is full");
    expect(writes()).toBe(0);
  });
}

test("isolated test-only preview Free plan exposes accurate upgrade notices without enabling premium controls",async({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.goto("http://127.0.0.1:3214/dashboard");
  await navigate(page,"Billing & Quota",true);
  await page.getByRole("button",{name:"Switch to Free",exact:true}).click();
  await page.reload();
  await navigate(page,"Destinations",true);
  const notice=page.locator('[data-plan-upgrade="automatic_replay"]').first();
  await expect(notice).toContainText("Requires Flex or Team");
  await expect(page.getByRole("button",{name:/^Auto-Replay:/})).toHaveCount(0);
  await notice.getByRole("link",{name:"View upgrade options"}).click();
  await expect(page.getByRole("heading",{name:"Billing, Prepaid Credits & Plan Quota"})).toBeVisible();
  await navigate(page,"Routing & Transforms",true);
  await expect(page.locator('[data-plan-upgrade="payload_transformations"]')).toBeVisible();
  await expect(page.getByLabel("Contract Mode:",{exact:true})).toBeDisabled();
  await page.getByRole("button",{name:"Edit",exact:true}).first().click();
  const dialog=page.getByRole("dialog",{name:"Edit Connection"});
  await dialog.getByText("Advanced conditions & mapping",{exact:true}).click();
  await expect(dialog.locator('[data-plan-upgrade="advanced_routing"]')).toContainText("Requires Flex or Team");
  await expect(dialog.getByRole("link",{name:"View upgrade options"})).toHaveCount(1);
  await expect(dialog.getByLabel("Payload conditions (JSON)")).toBeDisabled();
  await expect(dialog.getByLabel("Output mapping (JSON)")).toBeDisabled();
  await dialog.getByRole("button",{name:"Close connection dialog"}).click();
  await navigate(page,"Alerts & Issues",true);
  await expect(page.locator('[data-plan-upgrade="slack_alerts"]')).toContainText("Requires Flex or Team");
  await expect(page.locator('[data-plan-upgrade="custom_webhook_alerts"]')).toContainText("Requires Team");
  await expect(page.locator('[data-plan-upgrade="slack_alerts"]').getByRole("link")).toHaveCount(0);
  await page.getByRole("button",{name:"Add Channel"}).click();
  const channel=page.getByRole("dialog",{name:"Configure notification channel"});
  // Chromium exposes the disabled attribute on native options; Playwright’s
  // role-disabled predicate only checks the select in this version.
  await expect(channel.getByRole("option",{name:"Slack"})).toHaveAttribute("disabled","");
  await expect(channel.getByRole("link",{name:"View upgrade options"})).toHaveCount(1);
  await channel.getByRole("button",{name:"Close channel form"}).click();
  await navigate(page,"Workspace & Team",true);
  await expect(page.locator('[data-plan-upgrade="team_invitations"]')).toContainText("Requires Flex or Team");
  await expect(page.getByRole("button",{name:"Send Workspace Invite"})).toBeDisabled();
});

test("paid or unknown runtime and permission-denied controls are not mislabeled as an upgrade",async({page,context})=>{
  await liveFixture(page,context,{plan:"team",role:"viewer",catalog:false});
  await page.goto("/dashboard");
  await navigate(page,"Destinations",false);
  await expect(page.getByRole("heading",{name:"Upgrade fixture receiver"})).toBeVisible();
  await expect(page.getByRole("button",{name:"Auto-Replay: Unavailable"})).toBeDisabled();
  await expect(page.locator('[data-plan-upgrade="automatic_replay"]')).toHaveCount(0);
  await expect(page.locator('[data-plan-upgrade="advanced_recovery"]')).toHaveCount(0);
  await navigate(page,"Alerts & Issues",false);
  await expect(page.getByText("Notification configuration is not yet connected in Production.",{exact:false})).toBeVisible();
  await expect(page.locator('[data-plan-upgrade="slack_alerts"]')).toHaveCount(0);
});

test("authenticated managed Testing remains API-backed and does not upsell uncommissioned features",async({page,context})=>{
  const writes=await liveFixture(page,context,{plan:"free",role:"owner",catalog:true});
  const testProject="44444444-4444-4444-4444-444444444444";
  let testingReads=0,resourceReads=0;
  await page.route("**/api/dashboard/testing**",route=>{
    expect(route.request().method()).toBe("GET");
    const url=new URL(route.request().url()),query=url.searchParams;
    if(url.pathname.endsWith("/resources")){
      expect(query.get("workspace")).toBe(workspace);
      expect(query.get("project")).toBe(testProject);
      resourceReads++;
      return route.fulfill({json:{project_id:testProject,account_id:workspace,environment:"testing",providers:["custom"],key_scopes:["events:read","events:write"],can_manage:true,can_manage_keys:true,sources:[],routes:[],keys:[],destinations:[{id:destination,project_id:testProject,environment:"testing",is_active:true,updated_at:new Date().toISOString(),name:"Managed Testing receiver",url:"https://receiver.invalid",signing_protocol:"legacy"}]}});
    }
    if(query.get("section")==="workspaces")return route.fulfill({json:{user:{id:12,email:"fixture@example.invalid"},memberships:[{account_id:workspace,account_name:"Fixture Workspace",role:"owner"}],projects:[],capabilities:{}}});
    expect(query.get("workspace")).toBe(workspace);
    testingReads++;
    return route.fulfill({json:{projects:[{id:testProject,name:"Managed Testing fixture",account_id:workspace,role:"owner",environment:"testing",is_active:true}],limit:5}});
  });
  await page.goto("/dashboard?mode=testing&section=projects");
  await expect(page.getByRole("button",{name:/^Managed Testing fixture(?:\s*Active)?$/})).toBeVisible();
  await expect(page.locator("[data-plan-upgrade]")).toHaveCount(0);
  await navigate(page,"Destinations",false);
  await expect(page.getByRole("heading",{name:"Managed Testing receiver",exact:true})).toBeVisible();
  await expect(page.locator("[data-plan-upgrade]")).toHaveCount(0);
  await navigate(page,"Alerts & Issues",false);
  await expect(page.getByText("This feature is unavailable in Testing.",{exact:true})).toBeVisible();
  await expect(page.locator("[data-plan-upgrade]")).toHaveCount(0);
  await page.reload();
  await expect(page.getByText("This feature is unavailable in Testing.",{exact:true})).toBeVisible();
  await expect(page.locator("[data-plan-upgrade]")).toHaveCount(0);
  expect(testingReads).toBeGreaterThan(0);
  expect(resourceReads).toBeGreaterThan(0);
  expect(writes()).toBe(0);
});

test("manual replay runtime unavailability and viewer permissions never become an upsell",async({page,context})=>{
  const writes=await liveFixture(page,context,{plan:"team",role:"owner",catalog:true});
  await page.goto("/dashboard?mode=production&section=logs");
  await expect(page.locator("[data-replay-readiness]")).toContainText("Manual replay is included on every plan");
  await navigate(page,"DLQ & Auto-Replay",false);
  await expect(page.locator("[data-replay-readiness]")).toContainText("An upgrade is not required to restore it.");
  await expect(page.locator('[data-plan-upgrade="bulk_replay"]')).toHaveCount(0);
  expect(writes()).toBe(0);
});

test("replay readiness distinguishes plan inclusion, absent receipt, and actual scoped role",()=>{
  const base={runtime:"go",manual_available:true,available:false,included:true,max_batch:25};
  expect(replayReadinessMessage(base,"owner",true)).toContain("Bulk replay is included");
  expect(replayReadinessMessage(base,"owner",false)).toBeNull();
  expect(replayReadinessMessage({...base,included:false},"developer",true)).toBeNull();
  expect(replayReadinessMessage(null,"viewer",true)).toContain("requires a workspace developer");
  expect(replayReadinessMessage(null,"owner",true)).toContain("could not be confirmed");
  expect(replayReadinessMessage({...base,manual_available:false},"owner",false)).toContain("An upgrade is not required");
});
