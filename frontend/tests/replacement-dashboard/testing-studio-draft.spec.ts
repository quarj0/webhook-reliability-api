import {test,expect} from "@playwright/test";
import {createCipheriv,createHash,randomBytes,randomUUID} from "node:crypto";

const workspace="11111111-1111-1111-1111-111111111111",project="22222222-2222-2222-2222-222222222222";
const source="33333333-3333-3333-3333-333333333333",destination="44444444-4444-4444-4444-444444444444",receiptId="66666666-6666-6666-6666-666666666666",deliveryId="77777777-7777-7777-7777-777777777777";
function cookie(token="whrctl_fixture_not_a_real_token"){
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET||"replacement-dashboard-test-only-session-secret-123456789";
  const iv=randomBytes(12),cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const encrypted=Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt:Date.now()+1800000}),"utf8"),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString("base64url");
}
test("Testing Studio restores privately and saves default configuration only on explicit dispatch",async({browser,page,context})=>{
  const actor="81111111-1111-4111-8111-111111111111",otherActor="81111111-1111-4111-8111-222222222222";
  const raw='{ "value":9007199254740993, "a":1, "a":2, "exp":1e+2 }\n';
  const draftMap=new Map<string,{revision:string;draft:Record<string,unknown>}>();
  const site="http://127.0.0.1:3213";
  const updated=new Date().toISOString(),expires=new Date(Date.parse(updated)+48*3600000).toISOString();
  const base={project_id:project,environment:"testing",is_active:true,updated_at:updated};
  const inv={project_id:project,account_id:workspace,environment:"testing",providers:["custom"],
    key_scopes:["events:read","events:write"],can_manage:true,can_manage_keys:true,
    sources:[{...base,id:source,name:"QA source",provider:"custom"}],
    destinations:[{...base,id:destination,name:"QA receiver",url:"https://receiver.invalid",signing_protocol:"legacy"}],routes:[],keys:[]};
  let simulations=0,liveCalls=0,busySaves=0;
  let rejectOwner=false;
  const attemptIds:string[]=[];
  async function mock(owner:string,ctx:typeof context,token:string){
    await ctx.addCookies([{name:"hookstride_web_session",value:cookie(token),url:site,httpOnly:true}]);
    await ctx.route("**/api/dashboard/live**",route=>{liveCalls++;return route.fulfill({status:503});});
    await ctx.route(/\/api\/dashboard\/testing(?:\/resources)?(?:\?.*)?$/,route=>{
      const request=route.request(),u=new URL(request.url());
      if(request.method()!=="GET"){
        simulations++;
        const body=request.postDataJSON();
        attemptIds.push(body.fields.request_id);
        expect(body.action).toBe("studio-run");
        expect(body.studio_actor).toBe(owner);
        expect(body.workspace_id).toBe(workspace);
        expect(body.project_id).toBe(project);
        if(owner!==actor){
          expect(body.fields.source_id).toBe(source);
          expect(body.fields.http_status).toBe(200);
          return route.fulfill({status:500,json:{}});
        }
        expect(body.fields.destination_id).toBe(destination);
        expect(body.fields.source_id).toBeUndefined();
        expect(body.fields.event_type).toBe("fixture.saved");
        expect(body.fields.http_status).toBe(503);
        expect(body.fields.request_id).toMatch(/^[a-f0-9-]{36}$/i);
        if(rejectOwner)return route.fulfill({status:503,json:{}});
        return route.fulfill({status:201,json:{
          already_recorded:false,
          receipt:{id:receiptId,project_id:project,environment:"testing",status:"simulated",event_type:"fixture.saved",
            source_id:null,submitted_at:updated,expires_at:expires,
            deliveries:[{id:deliveryId,destination_id:destination,destination_name:"QA receiver",route_id:null,
              status:"simulated_retrying",http_status:503,body_digest:"a".repeat(64),body_size:2}]},
          preview:[{destination_id:destination,headers:{"X-Webhook-Timestamp":"1","X-Webhook-Signature":"v1=fixture"},
            body:"{}",network_sent:false}],
        }});
      }
      if(u.pathname.endsWith("/resources"))return route.fulfill({json:u.searchParams.get("section")==="resources"
        ?inv:{results:[],next_after:null,recovery_policy:{plan:"free",max_retries:5,max_manual:20,max_auto_per_event:0,auto_triggers:[]}}});
      if(u.searchParams.get("section")==="workspaces")
        return route.fulfill({json:{user:{id:owner,public_id:owner,email:"fixture@example.invalid"},
          memberships:[{account_id:workspace,account_name:"QA workspace",role:"developer"}],projects:[],capabilities:{}}});
      return route.fulfill({json:{projects:[{id:project,account_id:workspace,name:"QA Test",environment:"testing",
        is_active:true,role:"developer",updated_at:updated}],limit:5}});
    });
    await ctx.route(`**/api/testing/workspaces/${workspace}/projects/${project}/studio-draft`,route=>{
      const request=route.request(),h=request.headers();
      expect(h["x-hookstride-studio-actor"]).toBe(owner);
      expect(h["x-hookstride-studio-workspace"]).toBe(workspace);
      expect(h["x-hookstride-project-environment"]).toBe("v1:testing");
      const scope={actor:owner,workspace,project,environment:"testing"},saved=draftMap.get(owner);
      if(request.method()==="GET")return route.fulfill({json:{...scope,revision:saved?.revision??null,draft:saved?.draft??null}});
      expect(request.method()).toBe("PUT");
      const {revision:expected,...draft}=request.postDataJSON();
      if(expected!==(saved?.revision??null))return route.fulfill({status:409,json:{}});
      if(owner===actor&&busySaves++===0)
        return route.fulfill({status:503,json:{code:"STUDIO_DRAFT_BUSY"}});
      const revision=randomUUID();
      draftMap.set(owner,{revision,draft});
      return route.fulfill({json:{...scope,revision}});
    });
  }
  await mock(actor,context,"whrctl_fixture_new_testing_owner_session");
  const entry="/dashboard?mode=testing&section=test-studio";
  await page.goto(entry);
  await page.getByLabel("Simulation target",{exact:true}).selectOption("destination");
  await page.getByLabel("Event type",{exact:true}).fill("fixture.saved");
  await page.getByLabel("JSON payload",{exact:true}).fill(raw);
  await page.getByLabel("Simulated receiver response").selectOption("503");
  await expect(page.getByText("Last configuration saved for this project.")).toBeVisible();
  expect(draftMap.get(actor)?.draft).toEqual({mode:"destination",target:destination,event_type:"fixture.saved",
    payload_json:raw,http_status:503});
  await page.locator("nav").getByRole("button",{name:/^Delivery Inspector/}).click();
  await page.getByRole("button",{name:"Send Test Event",exact:true}).click();
  await expect(page.getByLabel("JSON payload",{exact:true})).toHaveValue(raw);
  await expect(page.getByLabel("Simulated receiver response")).toHaveValue("503");
  await page.reload();
  await expect(page.getByLabel("Simulation target",{exact:true})).toHaveValue("destination");
  await expect(page.getByLabel("Testing simulation resource")).toHaveValue(destination);
  expect(await page.evaluate(()=>JSON.stringify({...localStorage,...sessionStorage}))).not.toContain("9007199254740993");
  for(const owner of [actor,otherActor]){
    const fresh=await browser.newContext();
    try{
      await mock(owner,fresh,owner===actor?"whrctl_fixture_new_testing_owner_session":"whrctl_fixture_other_testing_owner");
      const next=await fresh.newPage();
      await next.goto(site+entry);
      if(owner===actor){
        await expect(next.getByLabel("JSON payload",{exact:true})).toHaveValue(raw);
        await expect(next.getByLabel("Simulated receiver response")).toHaveValue("503");
        expect(simulations).toBe(0);
        await next.getByRole("button",{name:"Dispatch signed simulation"}).click();
        await expect(next.getByText("Simulation recorded. No webhook was sent.")).toBeVisible();
        await expect(next.getByText("Computed signed preview · no network sent")).toBeVisible();
      }else{
        await expect(next.getByLabel("JSON payload",{exact:true})).toHaveValue("{}");
        await expect(next.getByLabel("Simulation target",{exact:true})).toHaveValue("source");
        // An untouched default is not silently persisted, nor dispatched.
        expect(draftMap.has(owner)).toBe(false);
        expect(simulations).toBe(1);
        await next.getByRole("button",{name:"Dispatch signed simulation"}).click();
        // The fixture refuses the simulation; the explicit configuration
        // preference is still saved, independently of delivery/simulation.
        await expect(next.getByText(/Simulation unconfirmed/)).toBeVisible();
        await expect(next.getByText("Last configuration saved for this project.")).toBeVisible();
        expect(draftMap.get(owner)?.draft).toEqual({mode:"source",target:source,
          event_type:"test.event",payload_json:"{}",http_status:200});
      }
    }finally{await fresh.close();}
  }
  expect(simulations).toBe(2);
  expect(busySaves).toBe(2);
  rejectOwner=true;
  await page.getByRole("button",{name:"Dispatch signed simulation"}).click();
  await expect(page.getByText(/Simulation unconfirmed/)).toBeVisible();
  const first=attemptIds.at(-1);
  const key="hookstride.dashboard.testing.pending-event.v2."+actor+"."+workspace+"."+project;
  const opaque=await page.evaluate(k=>sessionStorage.getItem(k),key);
  expect(JSON.parse(opaque!)).toEqual({id:first,draft:expect.stringMatching(/^[a-f0-9]{64}$/)});
  expect(opaque).not.toContain("9007199254740993");
  await page.reload();
  await expect(page.getByLabel("JSON payload",{exact:true})).toHaveValue(raw);
  await page.getByRole("button",{name:"Dispatch signed simulation"}).click();
  await expect(page.getByText(/Simulation unconfirmed/)).toBeVisible();
  expect(attemptIds.at(-1)).toBe(first);
  await context.unrouteAll({behavior:"wait"});
  await mock(otherActor,context,"whrctl_fixture_other_testing_owner");
  await page.goto(entry);
  await expect(page.getByLabel("JSON payload",{exact:true})).toHaveValue("{}");
  await page.getByRole("button",{name:"Dispatch signed simulation"}).click();
  await expect(page.getByText(/Simulation unconfirmed/)).toBeVisible();
  expect(attemptIds.at(-1)).not.toBe(first);
  expect(await page.evaluate(k=>sessionStorage.getItem(k),key)).toBe(opaque);
  const legacyKey="hookstride.dashboard.testing.pending-event."+workspace+"."+project;
  await page.evaluate(({k,id})=>sessionStorage.setItem(k,id),{k:legacyKey,id:randomUUID()});
  const before=simulations;
  await page.getByRole("button",{name:"Dispatch signed simulation"}).click();
  await expect(page.getByText(/previous simulation could not be associated/)).toBeVisible();
  expect(simulations).toBe(before);
  await page.getByRole("button",{name:"Start new simulation"}).click();
  await expect(page.getByText(/New simulation request selected/)).toBeVisible();
  expect(simulations).toBe(before);
  expect(await page.evaluate(k=>sessionStorage.getItem(k),legacyKey)).toBeNull();
  await page.evaluate(()=>{
    const original=Storage.prototype.setItem;
    Storage.prototype.setItem=function(key,value){
      if(key.startsWith("hookstride.dashboard.testing.pending-event.v2."))
        throw new DOMException("Fixture storage denied","QuotaExceededError");
      return original.call(this,key,value);
    };
  });
  await page.getByRole("button",{name:"Dispatch signed simulation"}).click();
  await expect(page.getByText(/No simulation was sent. Free browser storage/)).toBeVisible();
  expect(simulations).toBe(before);
  expect(liveCalls).toBe(0);
});

test("Testing draft BFF accepts only exact Testing session scope on real loopback TLS",async({browser})=>{
  const tls="https://127.0.0.1:3215",actor="81111111-1111-4111-8111-111111111111";
  const ctx=await browser.newContext({ignoreHTTPSErrors:true});
  try{
    const path=`${tls}/api/testing/workspaces/${workspace}/projects/${project}/studio-draft`;
    const headers={Origin:tls,"Content-Type":"application/json","X-Hookstride-Studio-Actor":actor,
      "X-Hookstride-Studio-Workspace":workspace,"X-Hookstride-Project-Environment":"v1:testing"};
    const draft={revision:null,mode:"destination",target:destination,event_type:"fixture.testing",
      payload_json:'{"value":9007199254740993,"a":1,"a":2}',http_status:503};
    expect((await ctx.request.get(path,{headers})).status()).toBe(401);
    await ctx.addCookies([{name:"hookstride_web_session",value:cookie("whrctl_testing_draft_fixture_owner"),url:tls,httpOnly:true}]);
    expect((await ctx.request.get(path,{headers:{...headers,"X-Hookstride-Project-Environment":"v1:production"}})).status()).toBe(400);
    expect((await ctx.request.put(path,{headers:{...headers,Origin:"https://foreign.invalid"},data:draft})).status()).toBe(403);
    expect((await ctx.request.put(path,{headers,data:{...draft,request_id:randomUUID()}})).status()).toBe(400);
    expect((await ctx.request.put(path,{headers,data:{...draft,payload_json:"[]"}})).status()).toBe(400);
    const runPath=`${tls}/api/dashboard/testing/resources`;
    const simulation={action:"studio-run",workspace_id:workspace,project_id:project,fields:{
      request_id:randomUUID(),destination_id:destination,event_type:"fixture.testing",payload:{},http_status:200}};
    expect((await ctx.request.post(runPath,{headers,data:simulation})).status()).toBe(400);
    expect((await ctx.request.post(runPath,{headers,data:{...simulation,studio_actor:source}})).status()).toBe(403);
    expect((await ctx.request.post(runPath,{headers,data:{...simulation,studio_actor:actor}})).status()).toBe(409);
    const saved=await ctx.request.put(path,{headers,data:draft});
    expect(saved.status()).toBe(200);
    expect(saved.headers()["cache-control"]).toBe("private, no-store");
    const savedReceipt=await saved.json();
    const rejected=await ctx.request.put(path,{headers,data:{...draft,revision:savedReceipt.revision,
      payload_json:JSON.stringify({credential:"whsec_"+"A".repeat(43)+"="})}});
    expect(rejected.status()).toBe(400);
    expect(await rejected.json()).toEqual({code:"STUDIO_CREDENTIAL_NOT_SAVED",detail:"Remove Hookstride credentials before saving."});
    const restored=await ctx.request.get(path,{headers});
    expect((await restored.json()).draft.payload_json).toBe(draft.payload_json);
    expect((await ctx.request.put(path,{headers,data:draft})).status()).toBe(409);
    expect((await ctx.request.get(path.replace(workspace,source),{headers})).status()).toBe(400);
    expect((await ctx.request.get(`${tls}/api/projects/${project}/studio-draft`,{headers})).status()).toBe(400);
  }finally{await ctx.close();}
});



test("actual Testing Studio fails closed rather than dispatching a seeded preview",async({page,context})=>{
  const site="http://127.0.0.1:3213";
  await context.addCookies([{name:"hookstride_web_session",value:cookie("whrctl_fixture_new_testing_owner_session"),url:site,httpOnly:true}]);
  const unexpected:string[]=[];
  await context.route(/\/api\/dashboard\/testing(?:\/resources)?(?:\?.*)?$/,route=>{
    const request=route.request(),u=new URL(request.url());
    if(request.method()!=="GET"||u.searchParams.get("section")!=="workspaces")unexpected.push(request.url());
    return route.fulfill({status:403,json:{}});
  });
  await page.goto("/dashboard?mode=testing&section=test-studio");
  await expect(page.getByText("Testing is unavailable for this workspace.")).toBeVisible();
  await expect(page.getByRole("button",{name:/Dispatch signed simulation|Dispatch Signed Test Event|Record simulation/})).toHaveCount(0);
  await expect(page.getByLabel("JSON event payload")).toHaveCount(0);
  expect(unexpected).toEqual([]);
});
