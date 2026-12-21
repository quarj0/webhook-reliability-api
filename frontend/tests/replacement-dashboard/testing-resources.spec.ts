import {test,expect} from "@playwright/test";
import {createCipheriv,createHash,randomBytes} from "node:crypto";

const workspace="11111111-1111-1111-1111-111111111111",project="22222222-2222-2222-2222-222222222222";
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
  const persisted={id:receiptId,project_id:project,environment:"testing",status:"simulated",event_type:"test.event",source_id:source,submitted_at:updated,expires_at:expires,deliveries:[{id:deliveryId,destination_id:destination,destination_name:"QA receiver",route_id:null,status:"simulated_delivered",http_status:200,body_digest:"a".repeat(64),body_size:2}]};
  let recorded=false;const writes:unknown[]=[];let productionCalls=0;
  await context.route("**/api/dashboard/live**",route=>{productionCalls++;return route.fulfill({status:503});});
  await context.route("**/api/dashboard/testing**",route=>{
    const request=route.request(),url=new URL(request.url());
    if(url.pathname.endsWith("/resources")){
      if(request.method()==="GET")return route.fulfill({json:url.searchParams.get("section")==="resources"?inv:{results:recorded?[persisted]:[],next_after:null}});
      const body=request.postDataJSON();expect(body.workspace_id).toBe(workspace);expect(body.project_id).toBe(project);writes.push(body);
      if(body.action==="create"&&body.kind==="keys"){
        const created={id:keyId,project_id:project,environment:"testing",name:body.fields.name,masked_key:secret.slice(0,15)+"…"+secret.slice(-4),scopes:body.fields.scopes,expires_at:expires,revoked_at:null};
        inv.keys=[created];return route.fulfill({status:201,json:{resource:created,secret}});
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
  await page.getByRole("button",{name:"Dispatch signed simulation"}).click();
  await expect(page.getByText("Simulation recorded. No webhook was sent.")).toBeVisible();
  await expect(page.getByText("Computed signed preview · no network sent")).toBeVisible();
  await page.locator("nav").getByRole("button",{name:/^Delivery Inspector/}).click();
  await expect(page.getByText(receiptId,{exact:true})).toBeVisible();
  await expect(page.getByText(/QA receiver · Simulated delivered · HTTP 200/)).toBeVisible();
  expect(writes).toHaveLength(2);expect(productionCalls).toBe(0);
  expect(await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]))).not.toContain(secret);
});
