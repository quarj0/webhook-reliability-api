import {test,expect} from "@playwright/test";
import {createCipheriv,createHash,randomBytes,randomUUID} from "node:crypto";
import {inventory} from "../../src/lib/testing-resources";

const workspace="11111111-1111-1111-1111-111111111111",project="22222222-2222-2222-2222-222222222222";
const source="33333333-3333-3333-3333-333333333333",destination="44444444-4444-4444-4444-444444444444",keyId="55555555-5555-5555-5555-555555555555",receiptId="66666666-6666-6666-6666-666666666666",deliveryId="77777777-7777-7777-7777-777777777777";
function cookie(token="whrctl_fixture_not_a_real_token"){
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET||"replacement-dashboard-test-only-session-secret-123456789";
  const iv=randomBytes(12),cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const encrypted=Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt:Date.now()+1800000}),"utf8"),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString("base64url");
}
test("persisted Testing resources and signed simulations remain isolated from Production",async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const updated=new Date().toISOString(),expires=new Date(Date.parse(updated)+48*3600000).toISOString();
  const base={project_id:project,environment:"testing",is_active:true,updated_at:updated};
  const inv={project_id:project,account_id:workspace,environment:"testing",providers:["custom","stripe"],key_scopes:["events:read","events:write"],can_manage:true,can_manage_keys:true,
    sources:[{...base,id:source,name:"QA source",provider:"stripe"}],destinations:[{...base,id:destination,name:"QA receiver",url:"https://receiver.invalid",signing_protocol:"legacy"}],routes:[] as unknown[],keys:[] as unknown[]};
  const secret="whtest_"+"a".repeat(64);
  const recoveryPolicy={plan:"free",max_retries:5,max_manual:20,max_auto_per_event:0,auto_triggers:[]};
  const initialRecovery={latest_http_status:400,status:"simulated_failed",retry_count:0,manual_count:0,attempts:[] as unknown[]};
  const persisted={id:receiptId,project_id:project,environment:"testing",status:"simulated",event_type:"test.event",source_id:source,submitted_at:updated,expires_at:expires,deliveries:[{id:deliveryId,destination_id:destination,destination_name:"QA receiver",route_id:null,status:"simulated_failed",http_status:400,body_digest:"a".repeat(64),body_size:2,recovery:initialRecovery}]};
  let recorded=false;const writes:unknown[]=[];let productionCalls=0;
  await context.route("**/api/dashboard/live**",route=>{productionCalls++;return route.fulfill({status:503});});
  await context.route("**/api/dashboard/testing**",route=>{
    const request=route.request(),url=new URL(request.url());
    if(url.pathname.endsWith("/resources")){
      if(request.method()==="GET")return route.fulfill({json:url.searchParams.get("section")==="resources"?inv:{results:recorded?[persisted]:[],next_after:null,recovery_policy:recoveryPolicy}});
      const body=request.postDataJSON();expect(body.workspace_id).toBe(workspace);expect(body.project_id).toBe(project);writes.push(body);
      if(body.action==="create"&&body.kind==="keys"){
        const created={id:keyId,project_id:project,environment:"testing",name:body.fields.name,masked_key:secret.slice(0,15)+"…"+secret.slice(-4),scopes:body.fields.scopes,expires_at:expires,revoked_at:null};
        inv.keys=[created];return route.fulfill({status:201,json:{resource:created,secret}});
      }
      if(body.action==="recover"){
        expect(body.id).toBe(deliveryId);expect(body.fields.kind).toBe("manual");
        const recovery={latest_http_status:200,status:"simulated_delivered",retry_count:0,manual_count:1,attempts:[{id:"88888888-8888-8888-8888-888888888888",kind:"manual",http_status:200,submitted_at:updated,recovery_evidence:null}]};
        persisted.deliveries[0].recovery=recovery;
        return route.fulfill({status:201,json:{...recovery,project_id:project,delivery_id:deliveryId,environment:"testing",expires_at:expires,network_sent:false,already_recorded:false}});
      }
      if(body.action==="run"){
        recorded=true;return route.fulfill({status:201,json:{receipt:persisted,already_recorded:false,preview:[{destination_id:destination,headers:{"X-Webhook-Timestamp":"1","X-Webhook-Signature":"v1=fixture"},body:"{}",network_sent:false}]}});
      }
      throw Error("Unexpected Testing mutation");
    }
    if(url.searchParams.get("section")==="workspaces")return route.fulfill({json:{user:{id:12,email:"fixture@example.invalid"},memberships:[{account_id:workspace,account_name:"QA workspace",role:"owner"}],projects:[],capabilities:{}}});
    return route.fulfill({json:{projects:[{id:project,account_id:workspace,name:"QA Test",environment:"testing",is_active:true,role:"owner",updated_at:updated}],limit:5}});
  });
  await page.goto("/dashboard?mode=testing&section=destinations");
  await expect(page.getByRole("heading",{name:"QA receiver"})).toBeVisible();
  await expect(page.getByText("Primary Order Fulfillment",{exact:true})).toHaveCount(0);
  await page.locator("nav").getByRole("button",{name:/^API Keys/}).click();
  await page.getByLabel("Key name").fill("Testing client");
  await page.getByRole("button",{name:"Create Testing API key"}).click();
  const reveal=page.getByRole("dialog",{name:"One-time Testing secret"});
  await expect(reveal).toContainText(secret);
  await reveal.getByRole("button",{name:"Done"}).click();
  await expect(page.getByText(secret,{exact:true})).toHaveCount(0);
  await page.getByRole("button",{name:"Send Test Event",exact:true}).click();
  await page.getByLabel("Simulated receiver response").selectOption("400");
  await page.getByRole("button",{name:"Dispatch signed simulation"}).click();
  await expect(page.getByText("Simulation recorded. No webhook was sent.")).toBeVisible();
  await expect(page.getByText("Computed signed preview · no network sent")).toBeVisible();
  await page.locator("nav").getByRole("button",{name:/^DLQ & Auto-Replay/}).click();
  await expect(page.getByText("Rehearse automatic recovery",{exact:true})).toBeVisible();
  await expect(page.getByRole("link",{name:"View upgrade options"})).toHaveAttribute("href","/dashboard?mode=production&section=billing");
  await page.locator("nav").getByRole("button",{name:/^Delivery Inspector/}).click();
  await expect(page.getByText(receiptId,{exact:true})).toBeVisible();
  await expect(page.getByText(/QA receiver · Simulated failed · HTTP 400/)).toBeVisible();
  await expect(page.getByText(/Latest simulated outcome: failed/)).toBeVisible();
  await page.getByRole("button",{name:"Record rehearsal"}).click();
  await expect(page.getByText(/Latest simulated outcome: delivered/)).toBeVisible();
  await expect(page.getByText("Rehearsal recorded. No payload was resent and no network delivery took place.")).toBeVisible();
  expect(writes).toHaveLength(3);expect(productionCalls).toBe(0);
  expect(await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]))).not.toContain(secret);
});


test("source decoder accepts more than 102 connections but preserves scope and inventory safety",()=>{
  const base={project_id:project,environment:"testing",is_active:true,updated_at:new Date().toISOString()};
  const sources=Array.from({length:105},(_,i)=>({...base,id:"00000000-0000-0000-0000-"+String(i+1).padStart(12,"0"),name:"Account "+i,provider:"stripe"}));
  const value={project_id:project,account_id:workspace,environment:"testing",providers:["stripe"],key_scopes:["events:read"],can_manage:true,can_manage_keys:true,sources,destinations:[],routes:[],keys:[]};
  expect(inventory(value,workspace,project)?.sources).toHaveLength(105);
  expect(inventory({...value,sources:[...sources,sources[0]]},workspace,project)).toBeNull();
  expect(inventory({...value,sources:[...sources.slice(1),{...sources[0],project_id:workspace}]},workspace,project)).toBeNull();
  expect(inventory({...value,sources:Array(1025).fill(sources[0])},workspace,project)).toBeNull();
  const policy={unlimited:true,commercial_limit:null,default_forwarding:true,simulation_only:true};
  const dest={...base,id:destination,name:"Shared receiver",url:"https://receiver.invalid",signing_protocol:"legacy"};
  const routes=sources.map((row,i)=>({...base,id:"10000000-0000-0000-0000-"+String(i+1).padStart(12,"0"),source_id:row.id,destination_id:destination,event_pattern:"*",conditions:{},payload_format:"envelope",field_map:{},is_source_default:true}));
  const full={...value,connection_count_policy:policy,destinations:[dest],routes};
  expect(inventory(full,workspace,project)?.routes).toHaveLength(105);
  expect(inventory({...full,connection_count_policy:undefined},workspace,project)).toBeNull();
  expect(inventory({...full,routes:[...routes.slice(1),{...routes[0],source_id:routes[1].source_id}]},workspace,project)).toBeNull();
});

test("Testing Studio privately restores its source/receiver, payload and response without running a simulation",async({browser,page,context})=>{
  const actor="81111111-1111-1111-1111-111111111111",otherActor="81111111-1111-1111-1111-222222222222";
  const raw='{ "value":9007199254740993, "a":1, "a":2, "exp":1e+2 }\n';
  const draftMap=new Map<string,{revision:string;draft:Record<string,unknown>}>();
  const site="http://127.0.0.1:3213";
  const updated=new Date().toISOString();
  const base={project_id:project,environment:"testing",is_active:true,updated_at:updated};
  const inv={project_id:project,account_id:workspace,environment:"testing",providers:["custom"],
    key_scopes:["events:read","events:write"],can_manage:true,can_manage_keys:true,
    sources:[{...base,id:source,name:"QA source",provider:"custom"}],
    destinations:[{...base,id:destination,name:"QA receiver",url:"https://receiver.invalid",signing_protocol:"legacy"}],routes:[],keys:[]};
  let simulations=0,liveCalls=0;
  async function mock(owner:string,ctx:typeof context,token:string){
    await ctx.addCookies([{name:"hookstride_web_session",value:cookie(token),url:site,httpOnly:true}]);
    await ctx.route("**/api/dashboard/live**",route=>{liveCalls++;return route.fulfill({status:503});});
    await ctx.route("**/api/dashboard/testing**",route=>{
      const request=route.request(),u=new URL(request.url());
      if(request.method()!=="GET"){simulations++;return route.fulfill({status:500,json:{}});}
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
      }else{
        await expect(next.getByLabel("JSON payload",{exact:true})).toHaveValue("{}");
        await expect(next.getByLabel("Simulation target",{exact:true})).toHaveValue("source");
      }
    }finally{await fresh.close();}
  }
  expect(simulations).toBe(0);
  expect(liveCalls).toBe(0);
});

test("Testing draft BFF accepts only exact Testing session scope on real loopback TLS",async({browser})=>{
  const tls="https://127.0.0.1:3215",actor="81111111-1111-1111-1111-111111111111";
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
    const saved=await ctx.request.put(path,{headers,data:draft});
    expect(saved.status()).toBe(200);
    expect(saved.headers()["cache-control"]).toBe("private, no-store");
    const restored=await ctx.request.get(path,{headers});
    expect((await restored.json()).draft.payload_json).toBe(draft.payload_json);
    expect((await ctx.request.put(path,{headers,data:draft})).status()).toBe(409);
    expect((await ctx.request.get(path.replace(workspace,source),{headers})).status()).toBe(400);
    expect((await ctx.request.get(`${tls}/api/projects/${project}/studio-draft`,{headers})).status()).toBe(400);
  }finally{await ctx.close();}
});
