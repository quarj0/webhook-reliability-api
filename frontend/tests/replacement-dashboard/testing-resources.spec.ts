import {test,expect} from "@playwright/test";
import {createCipheriv,createHash,randomBytes} from "node:crypto";

const workspace="11111111-1111-1111-1111-111111111111",project="22222222-2222-2222-2222-222222222222";
const accountActor="70ab5928-40d4-4d30-8f20-9f75851fc912";
const source="33333333-3333-3333-3333-333333333333",destination="44444444-4444-4444-4444-444444444444",keyId="55555555-5555-5555-5555-555555555555",receiptId="66666666-6666-6666-6666-666666666666",deliveryId="77777777-7777-7777-7777-777777777777";
function cookie(){
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET||"replacement-dashboard-test-only-session-secret-123456789";
  const iv=randomBytes(12),cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const encrypted=Buffer.concat([cipher.update(JSON.stringify({version:1,token:"whrctl_fixture_not_a_real_token",expiresAt:Date.now()+1800000}),"utf8"),cipher.final()]);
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
        const created={id:keyId,project_id:project,environment:"testing",name:body.fields.name,masked_key:secret.slice(0,15)+"…"+secret.slice(-4),scopes:body.fields.scopes,expires_at:new Date(Date.now()+body.fields.expires_days*86400000).toISOString(),revoked_at:null};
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
    if(url.searchParams.get("section")==="workspaces")return route.fulfill({json:{user:{id:accountActor,public_id:accountActor,email:"fixture@example.invalid"},memberships:[{account_id:workspace,account_name:"QA workspace",role:"owner"}],projects:[],capabilities:{}}});
    return route.fulfill({json:{projects:[{id:project,account_id:workspace,name:"QA Test",environment:"testing",is_active:true,role:"owner",updated_at:updated}],limit:5}});
  });
  await page.goto("/dashboard?mode=testing&section=destinations");
  await expect(page.getByRole("heading",{name:"QA receiver"})).toBeVisible();
  await expect(page.getByText("Primary Order Fulfillment",{exact:true})).toHaveCount(0);
  await page.locator("nav").getByRole("button",{name:/^API Keys/}).click();
  await expect(page.getByRole("heading",{name:"Scoped Project API Keys",exact:true})).toBeVisible();
  await page.getByRole("button",{name:"Create API Key"}).click();
  const create=page.getByRole("dialog",{name:"Create Scoped API Key"});
  await create.getByLabel("Key Name").fill("Testing client");
  await create.getByRole("button",{name:/Permissions \(Scopes\)/}).click();
  await create.getByRole("checkbox",{name:/events:write/}).check();
  await create.getByRole("button",{name:"Done",exact:true}).click();
  await create.getByRole("button",{name:"Generate Secret Key"}).click();
  await expect(page.getByTestId("one-time-api-key")).toHaveText(secret);
  await page.getByRole("button",{name:"Dismiss secret banner"}).click();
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
