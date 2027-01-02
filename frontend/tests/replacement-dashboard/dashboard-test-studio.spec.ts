import { createCipheriv, createHash, randomBytes, randomUUID } from "node:crypto";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { studioDraftScope } from "../../src/lib/studio-draft";
import { MANAGED_SOURCE_OPTIONS } from "../../src/lib/native-source-setup";

const site = "http://127.0.0.1:3213";
const project = "11111111-1111-1111-1111-111111111111";
const workspace = "22222222-2222-2222-2222-222222222222";
const primary = "33333333-3333-3333-3333-333333333333";
const secondary = "44444444-4444-4444-4444-444444444444";
const paused = "55555555-5555-5555-5555-555555555555";
const polling = "66666666-6666-6666-6666-666666666666";
const eventId = "77777777-7777-7777-7777-777777777777";
const auth = "whrctl_fixture_not_a_real_token";
const actor = "70ab5928-40d4-4d30-8f20-9f75851fc912";
const otherActor = "85ab5928-40d4-4d30-8f20-9f75851fc912";
type StoredDraft = {revision:string;draft:{destination:string;event_type:string;payload_json:string}};

async function session(context: BrowserContext, origin = site, token = auth) {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const encrypted = Buffer.concat([cipher.update(JSON.stringify({ version: 1, token, expiresAt: Date.now() + 600_000 })), cipher.final()]);
  await context.addCookies([{
    name: "hookstride_web_session", value: Buffer.concat([iv, cipher.getAuthTag(), encrypted]).toString("base64url"),
    url: origin, httpOnly: true,
  }]);
}

async function mockStudio(page: Page, role: string, secondActive = () => true, user = actor,
  drafts = new Map<string, StoredDraft>()) {
  await page.route(`**/api/projects/${project}/studio-draft`, async route => {
    const headers = route.request().headers();
    if (!["owner","developer","admin"].includes(role) || headers["x-hookstride-studio-actor"] !== user
        || headers["x-hookstride-studio-workspace"] !== workspace
        || headers["x-hookstride-project-environment"] !== "v1:production")
      return route.fulfill({status:403,json:{}});
    expect(headers["x-hookstride-delivery-key"]).toBeUndefined();
    const scope={actor:user, workspace, project, environment:"production"};
    const saved = drafts.get(user);
    if (route.request().method() === "GET")
      return route.fulfill({status:200,json:{...scope,revision:saved?.revision??null,draft:saved?.draft??null}});
    const body=route.request().postDataJSON();
    expect(route.request().method()).toBe("PUT");
    if(body.revision !== (saved?.revision??null))return route.fulfill({status:409,json:{}});
    const {revision:previous,...draft}=body;
    expect(previous).toBe(saved?.revision??null);
    const revision=randomUUID();
    drafts.set(user,{revision,draft});
    return route.fulfill({status:200,json:{...scope,revision}});
  });
  const target = (id: string, name: string, transport = "http", active = true, signing_protocol = "hookstride_hmac") =>
    ({ id, name, url: "https://receiver.example.invalid", transport, is_active: active, signing_protocol });
  await page.route("**/api/dashboard/delivery-stream**", route => route.fulfill({ status: 204 }));
  await page.route("**/api/dashboard/live**", route => {
    const section = new URL(route.request().url()).searchParams.get("section");
    if (!section) return route.fulfill({ json: {
      user:{id:user,public_id:user, email: "fixture@example.invalid"},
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
  await page.route(`**/api/projects/${project}/destinations/${secondary}/go-test*`, async route => {
    expect(route.request().headers()["x-hookstride-delivery-key"]).toBeUndefined();
    if (route.request().method() === "GET") return route.fulfill({status:200,json:{
      project, destination:secondary, workflow:"test_studio_v1", authorization:"dashboard_session", dispatch:"live",
    }});
    const body = route.request().postDataJSON();
    bodies.push(body);
    if (bodies.length === 1) return route.fulfill({status: 503, json: {detail: "fixture timeout"}});
    secondActive = false; // Inventory refresh must not silently choose the default receiver.
    return route.fulfill({status: 202, json: {
      id: eventId, project, destination: secondary, workflow: "test_studio_v1", request_id: body.request_id, authorization:"dashboard_session",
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
  await expect(page.locator('input[name="delivery_key"]')).toHaveCount(0);
  await expect(payload).toHaveValue(/"test": true/);
  const dispatch = page.getByRole("button", {name:"Dispatch Signed Test Event"});
  await payload.fill("{broken");
  await dispatch.click();
  await expect(studio.getByRole("alert")).toContainText("valid JSON");
  expect(bodies).toEqual([]);
  const raw = '{"value":9007199254740993}';
  await payload.fill(raw);
  await page.getByRole("textbox", {name:"Event Type"}).fill("fixture.custom");
  await dispatch.click();
  await expect(studio.getByRole("alert")).toContainText("may have been accepted");
  await dispatch.click();
  await expect(page.getByRole("status").filter({hasText:"Signed test accepted"})).toContainText("not a receiver confirmation");
  await expect(page.getByText(eventId, {exact:true})).toBeVisible();
  await expect(select).toHaveValue("");
  await expect(studio.getByText("The selected receiver is no longer active.", {exact:false})).toBeVisible();
  expect(bodies).toHaveLength(2);
  expect(bodies[1]).toEqual(bodies[0]);
  expect(bodies[1]).toMatchObject({event_type:"fixture.custom", payload_json:raw, workflow:"test_studio_v1"});
  const secrets = await page.evaluate(() => JSON.stringify({...sessionStorage, ...localStorage}));
  expect(secrets).not.toContain("whrks_");
  expect(secrets).not.toContain(raw);
  await page.getByRole("button", {name:"Inspect event", exact:true}).click();
  await expect(page).toHaveURL(/section=logs/);
});

test("Production viewers see a reason and never receive enabled dispatch", async ({page, context}) => {
  await session(context);
  await mockStudio(page, "viewer");
  await page.goto("/dashboard?mode=production&section=test-studio");
  await expect(page.getByText("Your project role can view destinations but cannot dispatch a test.")).toBeVisible();
  await expect(page.getByRole("button", {name:"Dispatch Signed Test Event"})).toBeDisabled();
  await expect(page.locator('input[name="delivery_key"]')).toHaveCount(0);
});

test("pending Production setup is explained without sending a test", async ({page, context}) => {
  await session(context);
  await mockStudio(page, "developer");
  const methods:string[]=[];
  await page.route(`**/api/projects/${project}/destinations/${primary}/go-test*`, route=>{
    methods.push(route.request().method());
    return route.fulfill({status:503,json:{code:"PROJECT_DELIVERY_PENDING",
      detail:"Production delivery setup is pending for this project. No test was sent."}});
  });
  await page.goto("/dashboard?mode=production&section=test-studio");
  await page.getByRole("combobox",{name:"Target Destination"}).selectOption(primary);
  await expect(page.getByText("Production delivery setup is pending for this project. No test was sent.")).toBeVisible();
  await expect(page.getByRole("button",{name:"Dispatch Signed Test Event"})).toBeDisabled();
  expect(methods.every(method=>method==="GET")).toBe(true);
});

test("the test relay preserves only the scoped provisioning-pending reason", async ({browser}) => {
  const tls = "https://127.0.0.1:3215";
  const context = await browser.newContext({ignoreHTTPSErrors:true});
  try {
    await session(context,tls,"whrctl_studio_pending_fixture_only");
    const path = `${tls}/api/projects/${project}/destinations/${secondary}/go-test`;
    for (const workflow of ["test_studio_v1","destination_quick_test_v1"]) {
      const response = await context.request.get(path+"?workflow="+workflow);
      expect(response.status()).toBe(503);
      expect(await response.json()).toEqual({code:"PROJECT_DELIVERY_PENDING",
        detail:"Production delivery setup is pending for this project. No test was sent."});
    }
    const foreign = await context.request.get(path.replace(secondary,primary)+"?workflow=test_studio_v1");
    expect(foreign.status()).not.toBe(200);
  } finally { await context.close(); }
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
  await expect(page.getByRole("heading", {name:"Inbound Webhook Sources",level:1,exact:true})).toBeVisible();
  await expect(page.getByRole("button", {name:/Sample Sources/})).toHaveCount(0);
});

test("Production Studio fails closed if exact destination session capability is missing", async ({page,context}) => {
  await session(context);
  await mockStudio(page,"developer");
  let posts=0, unavailable=false;
  await page.route(`**/api/projects/${project}/destinations/${secondary}/go-test*`, async route => {
    if (route.request().method() !== "GET") { posts++; return route.fulfill({status:500,json:{}}); }
    if (unavailable) return route.fulfill({status:503,json:{}});
    return route.fulfill({status:200,json:{project,destination:primary,
      authorization:"dashboard_session",dispatch:"live",workflow:"test_studio_v1"}});
  });
  await page.goto("/dashboard?mode=production&section=test-studio");
  await page.getByRole("combobox",{name:"Target Destination"}).selectOption(secondary);
  await expect(page.getByText("Dashboard session tests are unavailable for this destination.",{exact:false})).toBeVisible();
  await expect(page.getByRole("button",{name:"Dispatch Signed Test Event"})).toBeDisabled();
  await expect(page.locator('input[name="delivery_key"]')).toHaveCount(0);
  unavailable=true;
  await page.getByRole("button",{name:"Check again"}).click();
  await expect(page.getByText(/could not confirm test access/)).toBeVisible();
  await expect(page.getByRole("button",{name:"Dispatch Signed Test Event"})).toBeDisabled();
  expect(posts).toBe(0);
});

test("real TLS BFF uses only canonical session endpoints, checks exact receipt and rejects key injection", async ({browser}) => {
  const tls = "https://127.0.0.1:3215";
  const context = await browser.newContext({ignoreHTTPSErrors:true});
  try {
    await session(context,tls,"whrctl_studio_session_fixture_only");
    const path = `${tls}/api/projects/${project}/destinations/${secondary}/go-test`;
    const headers = {Origin:tls,"Content-Type":"application/json"};
    const id="88888888-8888-8888-8888-888888888888";
    const studio = {request_id:id,workflow:"test_studio_v1",event_type:"fixture.custom",payload_json:'{"ok":true}'};
    const noSession=await browser.newContext({ignoreHTTPSErrors:true});
    try {
      expect((await noSession.request.get(path+"?workflow=test_studio_v1")).status()).toBe(401);
      expect((await noSession.request.post(path,{headers,data:studio})).status()).toBe(401);
      await session(noSession,tls,"whrctl_studio_fixture_revoked");
      expect((await noSession.request.get(path+"?workflow=destination_quick_test_v1")).status()).toBe(401);
      expect((await noSession.request.post(path,{headers,data:{request_id:id}})).status()).toBe(401);
    } finally { await noSession.close(); }
    const unavailable=path.replace(secondary,primary);
    for (const workflow of ["test_studio_v1","destination_quick_test_v1"]) {
      const unavailableRead=await context.request.get(unavailable+"?workflow="+workflow);
      expect(unavailableRead.status()).toBe(503);
      expect(await unavailableRead.json()).toEqual({detail:"Dashboard session tests are not ready for this destination."});
      const unavailableSend=await context.request.post(unavailable,{headers,
        data:workflow==="test_studio_v1"?studio:{request_id:id}});
      expect(unavailableSend.status()).toBe(503);
      expect(await unavailableSend.json()).not.toHaveProperty("id");
    }
    const readiness=await context.request.get(path+"?workflow=test_studio_v1");
    expect(readiness.status()).toBe(200);
    expect(await readiness.json()).toEqual({project,destination:secondary,workflow:"test_studio_v1",
      authorization:"dashboard_session",dispatch:"live"});
    const quick=await context.request.get(path+"?workflow=destination_quick_test_v1");
    expect(quick.status()).toBe(200);
    const duplicate=await context.request.get(path+"?workflow=test_studio_v1&workflow=test_studio_v1");
    expect(duplicate.status()).toBe(400);
    const foreign=await context.request.get(path.replace(secondary,paused)+"?workflow=test_studio_v1");
    expect(foreign.status()).toBe(404);
    const wrongOrigin=await context.request.post(path,{headers:{...headers,Origin:"https://foreign.example.invalid"},data:studio});
    expect(wrongOrigin.status()).toBe(403);
    const credential=await context.request.post(path,{headers:{...headers,"X-Hookstride-Delivery-Key":"synthetic-never-forward"},data:studio});
    expect(credential.status()).toBe(400);
    const bodyCredential=await context.request.post(path,{headers,data:{...studio,delivery_key:"synthetic-never-forward"}});
    expect(bodyCredential.status()).toBe(400);
    const accepted=await context.request.post(path,{headers,data:studio});
    expect(accepted.status()).toBe(202);
    const receipt=await accepted.json();
    expect(receipt).toEqual({id:eventId,project,destination:secondary,request_id:id,
      workflow:"test_studio_v1",authorization:"dashboard_session"});
    const retried=await context.request.post(path,{headers,data:studio});
    expect(await retried.json()).toEqual(receipt);
    const quickReceipt=await context.request.post(path,{headers,data:{request_id:id}});
    expect(quickReceipt.status()).toBe(202);
    expect((await quickReceipt.json()).workflow).toBe("destination_quick_test_v1");
    const crossed=await context.request.post(path,{headers,data:{...studio,event_type:"wrong.receipt"}});
    expect(crossed.status()).toBe(503);
  } finally { await context.close(); }
});

test("Production source picker lists only confirmed setup providers and complete inventory filters stay local", async ({page,context})=>{
  await session(context);
  await mockStudio(page,"developer");
  let reads=0, catalogReads=0;
  let advertised=["github","medusa_cloud"];
  await page.route("**/api/public-source-catalog",route=>{catalogReads++;return route.abort();});
  await page.route("**/api/dashboard/live**",route=>{
    const query=new URL(route.request().url()).searchParams;
    if(query.get("section")!=="sources"||!query.has("sourcePage"))return route.fallback();
    reads++;
    return route.fulfill({json:{
      sources:[{id:primary,name:"Existing receiver",provider:"custom",routing:"rules",is_active:true}],
      sourcePagination:{page:1,count:1,limit:12,providerCounts:{custom:1}},
      capabilities:{createSource:true},customSetupAvailable:true,nativeSetupProviders:advertised,
    }});
  });
  await page.goto("/dashboard?mode=production&section=sources");
  await expect(page.getByText("Existing receiver")).toBeVisible();
  for(const name of ["All (1)","Custom HMAC (1)","Custom HMAC (1)","All (1)"]){
    await page.getByRole("button",{name,exact:true}).click();
    await expect(page.getByText("Existing receiver")).toBeVisible();
  }
  expect(reads).toBe(1);
  await expect(page.getByRole("button",{name:"Source Catalog"})).toHaveCount(0);
  await page.getByRole("button",{name:"New Source"}).click();
  await page.getByRole("button",{name:"Provider",exact:true}).click();
  const list=page.getByRole("listbox",{name:"Provider"});
  await expect(list.getByRole("option")).toHaveCount(3);
  await expect(list.getByRole("option",{name:"GitHub",exact:true})).toBeVisible();
  await expect(list.getByRole("option",{name:"Braintree",exact:true})).toHaveCount(0);
  await expect(list.getByText("Other providers",{exact:true})).toHaveCount(0);
  await list.getByRole("option",{name:"Medusa Cloud"}).click();
  await expect(page.getByLabel("Provider Signing Secret")).toBeVisible();
  await page.getByRole("button",{name:"Cancel",exact:true}).click();
  // Full commissioned scope: 99 registered verified managed slugs plus
  // Custom HMAC. No unauthenticated public-directory fallback.
  advertised=MANAGED_SOURCE_OPTIONS.map(([slug])=>slug);
  expect(advertised).toHaveLength(99);
  await page.reload();
  await page.getByRole("button",{name:"New Source"}).click();
  await page.getByRole("button",{name:"Provider",exact:true}).click();
  await expect(list.getByRole("option")).toHaveCount(100);
  expect(await list.evaluate(el=>el.scrollHeight>el.clientHeight)).toBe(true);
  await expect(list.getByRole("option",{name:"Braintree",exact:true})).toHaveCount(0);
  await expect(list.getByRole("option",{name:"Medusa Cloud",exact:true})).toHaveCount(1);
  expect(catalogReads).toBe(0);
});

test("last valid Studio configuration restores across navigation, reload and a fresh signed-in context without dispatch", async ({browser,page,context}) => {
  const drafts=new Map<string, StoredDraft>();
  const raw='{ "amount":9007199254740993, "a":1, "a":2, "exp":1e+02 }\n';
  const event="fixture.persist";
  let dispatches=0;
  await session(context);
  await mockStudio(page,"developer",()=>true,actor,drafts);
  await page.route("**/go-test*", route => {
    if(route.request().method() !== "GET")dispatches++;
    return route.fulfill({status:503,json:{}});
  });
  await page.goto("/dashboard?mode=production&section=test-studio");
  await page.getByRole("combobox",{name:"Target Destination"}).selectOption(secondary);
  await page.getByRole("textbox",{name:"Event Type"}).fill(event);
  await page.getByRole("textbox",{name:"JSON Event Payload"}).fill(raw);
  await expect(page.getByRole("status").filter({hasText:"Last configuration saved for this project."})).toBeVisible();
  expect(drafts.get(actor)?.draft).toEqual({destination:secondary,event_type:event,payload_json:raw});
  await page.getByRole("textbox",{name:"JSON Event Payload"}).fill("{invalid");
  await expect(page.getByText("Choose an active receiver and enter valid JSON to save.")).toBeVisible();
  await page.goto("/dashboard?mode=production&section=overview");
  await page.getByRole("button",{name:"Send Test Event",exact:true}).last().click();
  await expect(page.getByRole("combobox",{name:"Target Destination"})).toHaveValue(secondary);
  await expect(page.getByRole("textbox",{name:"JSON Event Payload"})).toHaveValue(raw);
  await page.reload();
  await expect(page.getByRole("textbox",{name:"Event Type"})).toHaveValue(event);
  expect(await page.evaluate(()=>JSON.stringify({...sessionStorage,...localStorage}))).not.toContain("9007199254740993");
  for (const [user, token] of [[actor,"whrctl_fixture_new_owner_session"],[otherActor,"whrctl_fixture_other_owner"]]){
    const fresh=await browser.newContext();
    try{
      await session(fresh,site,token);
      const next=await fresh.newPage();
      await mockStudio(next,"developer",()=>true,user,drafts);
      await next.route("**/go-test*",route=>{
        if(route.request().method()!=="GET")dispatches++;
        return route.fulfill({status:503,json:{}});
      });
      await next.goto(site+"/dashboard?mode=production&section=test-studio");
      const payload=next.getByRole("textbox",{name:"JSON Event Payload"});
      if(user===actor){
        await expect(payload).toHaveValue(raw);
        await expect(next.getByRole("combobox",{name:"Target Destination"})).toHaveValue(secondary);
      }else{
        await expect(payload).toHaveValue(/"test": true/);
        await expect(next.getByRole("combobox",{name:"Target Destination"})).toHaveValue("");
      }
      expect(await next.evaluate(()=>JSON.stringify({...sessionStorage,...localStorage}))).not.toContain("9007199254740993");
    } finally{await fresh.close();}
  }
  expect(dispatches).toBe(0);
});

test("concurrent last configuration change is not silently overwritten by a stale editor", async ({page,context}) => {
  const drafts=new Map<string, StoredDraft>();
  await session(context);
  await mockStudio(page,"developer",()=>true,actor,drafts);
  await page.route("**/go-test*",route=>route.fulfill({status:503,json:{}}));
  await page.goto("/dashboard?mode=production&section=test-studio");
  const select=page.getByRole("combobox",{name:"Target Destination"});
  await expect(select).toBeEnabled();
  drafts.set(actor,{revision:randomUUID(),draft:{destination:primary,event_type:"other.tab",payload_json:'{"newer":true}'}});
  await select.selectOption(secondary);
  await page.getByRole("textbox",{name:"JSON Event Payload"}).fill('{"older":true}');
  await expect(page.getByText(/Configuration changed elsewhere. Reload before saving/)).toBeVisible();
  await page.getByRole("textbox",{name:"Event Type"}).fill("another.edit");
  expect(drafts.get(actor)?.draft.payload_json).toBe('{"newer":true}');
  await page.reload();
  await expect(page.getByRole("textbox",{name:"JSON Event Payload"})).toHaveValue('{"newer":true}');
});

test("TLS draft BFF rejects injected credentials, wrong scope, cross-origin, stale revision and another signed-in actor", async ({browser}) => {
  const tls="https://127.0.0.1:3215";
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  const other=await browser.newContext({ignoreHTTPSErrors:true});
  try{
    const path=`${tls}/api/projects/${project}/studio-draft`;
    const headers={Origin:tls,"Content-Type":"application/json","X-Hookstride-Studio-Actor":actor,
      "X-Hookstride-Studio-Workspace":workspace,"X-Hookstride-Project-Environment":"v1:production"};
    const draft={revision:null,destination:secondary,event_type:"fixture.draft",payload_json:'{"value":9007199254740993,"a":1,"a":2}'};
    expect((await context.request.get(path,{headers})).status()).toBe(401);
    await session(context,tls,"whrctl_studio_draft_fixture_owner_a");
    const initial=await context.request.get(path,{headers});
    expect(initial.status()).toBe(200);
    expect(initial.headers()["cache-control"]).toBe("private, no-store");
    expect((await initial.json()).draft).toBeNull();
    expect((await context.request.put(path,{headers:{...headers,Origin:"https://foreign.example.invalid"},data:draft})).status()).toBe(403);
    expect((await context.request.put(path,{headers:{...headers,"X-Hookstride-Delivery-Key":"fixture-never-forward"},data:draft})).status()).toBe(400);
    expect((await context.request.put(path,{headers,data:{...draft,delivery_key:"fixture-never-forward"}})).status()).toBe(400);
    expect((await context.request.get(path,{headers:{...headers,"X-Hookstride-Project-Environment":"v1:testing"}})).status()).toBe(400);
    const saved=await context.request.put(path,{headers,data:draft});
    expect(saved.status()).toBe(200);
    const savedReceipt=await saved.json();
    expect(savedReceipt.draft).toBeUndefined();
    const syntheticCredential="whrks_"+"a".repeat(16)+"_"+"B".repeat(43);
    const rejected=await context.request.put(path,{headers,data:{...draft,revision:savedReceipt.revision,
      payload_json:JSON.stringify({credential:syntheticCredential})}});
    expect(rejected.status()).toBe(400);
    expect(await rejected.json()).toEqual({code:"STUDIO_CREDENTIAL_NOT_SAVED",detail:"Remove Hookstride credentials before saving."});
    const retained=await (await context.request.get(path,{headers})).json();
    expect(retained.revision).toBe(savedReceipt.revision);
    expect(retained.draft.payload_json).toBe(draft.payload_json);
    await session(context,tls,"whrctl_studio_draft_fixture_owner_a2");
    expect((await (await context.request.get(path,{headers})).json()).draft.payload_json).toBe(draft.payload_json);
    expect((await context.request.put(path,{headers,data:draft})).status()).toBe(409);
    await session(other,tls,"whrctl_studio_draft_fixture_owner_b");
    expect((await other.request.get(path,{headers})).status()).toBe(403);
    expect((await other.request.put(path,{headers,data:draft})).status()).toBe(403);
    expect((await (await other.request.get(path,{headers:{...headers,"X-Hookstride-Studio-Actor":otherActor}})).json()).draft).toBeNull();
    expect((await context.request.get(path.replace(project,paused),{headers})).status()).toBe(404);
  }finally{await context.close();await other.close();}
});

test("the draft scope uses the verified dashboard Production identity, never Testing",()=>{
  expect(studioDraftScope(JSON.stringify([actor,workspace,"Production","developer"])+":"+project,project))
    .toEqual({actor,workspace,project,environment:"production"});
  expect(studioDraftScope(JSON.stringify([actor,workspace,"Production","developer"])+":"+secondary,project)).toBeNull();
  expect(studioDraftScope(JSON.stringify([actor,workspace,"Testing","developer"])+":"+project,project)).toBeNull();
  expect(studioDraftScope(JSON.stringify([actor,workspace,"Production","viewer"])+":"+project,project)).toBeNull();
});

test("uncertain preference save neither delays explicit dispatch nor reports saved",async({page,context})=>{
  await session(context);
  await mockStudio(page,"developer");
  let writes=0, dispatches=0;
  let finishSave:()=>void=()=>{};
  const saveGate=new Promise<void>(resolve=>{finishSave=resolve;});
  await page.route(`**/api/projects/${project}/studio-draft`,async route=>{
    if(route.request().method()==="GET")return route.fallback();
    writes++;
    await saveGate;
    return route.fulfill({status:503,json:{detail:"Fixture cannot confirm preference save."}});
  });
  await page.route(`**/api/projects/${project}/destinations/${secondary}/go-test*`,async route=>{
    if(route.request().method()==="GET")return route.fulfill({status:200,json:{
      project,destination:secondary,workflow:"test_studio_v1",authorization:"dashboard_session",dispatch:"live",
    }});
    ++dispatches;
    const body=route.request().postDataJSON();
    return route.fulfill({status:202,json:{id:eventId,project,destination:secondary,workflow:"test_studio_v1",
      request_id:body.request_id,authorization:"dashboard_session"}});
  });
  try{
    await page.goto("/dashboard?mode=production&section=test-studio");
    await page.getByRole("combobox",{name:"Target Destination"}).selectOption(secondary);
    await page.getByRole("textbox",{name:"JSON Event Payload"}).fill('{"test":true,"case":"uncertain"}');
    await page.getByRole("button",{name:"Dispatch Signed Test Event"}).click();
    // The preference response is deliberately still blocked. Dispatch and its
    // result controls must be independent from a slow/failed preference save.
    await expect.poll(()=>writes).toBe(1);
    await expect.poll(()=>dispatches).toBe(1);
    await expect(page.getByRole("status").filter({hasText:"Signed test accepted"})).toBeVisible();
    await expect(page.getByRole("button",{name:"Inspect event",exact:true})).toBeEnabled();
    await expect(page.getByText("Saving configuration…",{exact:true})).toBeVisible();
  }finally{finishSave();}
  await expect(page.getByText(/Save could not be confirmed. Reload to check/)).toBeVisible();
  await expect(page.getByText("Last configuration saved for this project.",{exact:true})).toHaveCount(0);
  expect(writes).toBe(1);
  expect(dispatches).toBe(1);
});

test("recognized credential save rejection is safe and a subsequent ordinary edit can save",async({page,context})=>{
  await session(context);
  const drafts=new Map<string,StoredDraft>();
  await mockStudio(page,"developer",()=>true,actor,drafts);
  const synthetic="whrks_"+"a".repeat(16)+"_"+"B".repeat(43);
  let rejected=0;
  await page.route(`**/api/projects/${project}/studio-draft`,route=>{
    if(route.request().method()==="PUT"&&route.request().postDataJSON().payload_json.includes(synthetic)){
      rejected++;
      return route.fulfill({status:400,json:{code:"STUDIO_CREDENTIAL_NOT_SAVED",detail:synthetic}});
    }
    return route.fallback();
  });
  let dispatches=0;
  await page.route("**/go-test*",route=>{
    if(route.request().method()!=="GET")dispatches++;
    return route.fulfill({status:503,json:{}});
  });
  await page.goto("/dashboard?mode=production&section=test-studio");
  await page.getByRole("combobox",{name:"Target Destination"}).selectOption(secondary);
  const payload=page.getByRole("textbox",{name:"JSON Event Payload"});
  await payload.fill(JSON.stringify({fixture:synthetic}));
  await expect(page.getByText("Remove Hookstride credentials from the configuration before saving.")).toBeVisible();
  expect(drafts.has(actor)).toBe(false);
  expect(rejected).toBe(1);
  const safe='{"token":"order-tag","value":9007199254740993}';
  await payload.fill(safe);
  await expect(page.getByText("Last configuration saved for this project.",{exact:true})).toBeVisible();
  expect(drafts.get(actor)?.draft.payload_json).toBe(safe);
  expect(await page.evaluate(()=>JSON.stringify({...localStorage,...sessionStorage}))).not.toContain(synthetic);
  expect(dispatches).toBe(0);
});
