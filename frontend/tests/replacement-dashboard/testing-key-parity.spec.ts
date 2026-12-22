import { expect, test } from "@playwright/test";
import { createCipheriv, createHash, randomBytes } from "node:crypto";

const workspace="11111111-1111-1111-1111-111111111111",project="22222222-2222-2222-2222-222222222222";
const actor="70ab5928-40d4-4d30-8f20-9f75851fc912";
const original="33333333-3333-4333-8333-333333333333",replacement="44444444-4444-4444-8444-444444444444";
function cookie(){
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET||"replacement-dashboard-test-only-session-secret-123456789";
  const iv=randomBytes(12),cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const data=Buffer.concat([cipher.update(JSON.stringify({version:1,token:"whrctl_fixture_not_a_real_token",expiresAt:Date.now()+1800000})),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),data]).toString("base64url");
}
function hold(){let release=()=>{};const wait=new Promise<void>(resolve=>{release=resolve;});return{wait,release};}
const inventory=(keys:unknown[])=>({project_id:project,account_id:workspace,environment:"testing",providers:[],key_scopes:["events:read","events:write"],can_manage:true,can_manage_keys:true,sources:[],destinations:[],routes:[],keys});
const raw="whtest_"+"a".repeat(64),rotated="whtest_"+"b".repeat(64);
const key=(id:string,secret:string,name:string,scopes:string[],expires:string,revoked_at:string|null=null)=>({
  id,project_id:project,environment:"testing",name,scopes,expires_at:expires,revoked_at,
  masked_key:secret.slice(0,15)+"…"+secret.slice(-4),
});

test("rich Testing key modal uses only actual scoped receipts, keeps controls and one-time secret local",async({page,context})=>{
  await page.setViewportSize({width:390,height:844});
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const first=hold(),reread=hold();
  let reads=0,production=0;
  const expiry=new Date(Date.now()+90*86400000).toISOString();
  const initial=key(original,raw,"Sandbox client",["events:read","events:write"],expiry);
  const next=key(replacement,rotated,initial.name,initial.scopes,expiry);
  let rows:unknown[]=[];
  const writes:Array<{action:string;kind:string;id?:string;fields:Record<string,unknown>}>=[];
  await page.route("**/api/dashboard/live**",route=>{production++;return route.fulfill({status:503});});
  await page.route("**/api/dashboard/testing**",async route=>{
    const url=new URL(route.request().url()),part=url.searchParams.get("section");
    if(url.pathname.endsWith("/resources")){
      if(route.request().method()==="GET"){
        expect(url.searchParams.get("workspace")).toBe(workspace);
        expect(url.searchParams.get("project")).toBe(project);
        if(++reads===1)await first.wait;
        if(reads===2)await reread.wait;
        return route.fulfill({json:inventory(rows)});
      }
      const data=route.request().postDataJSON();expect(data.workspace_id).toBe(workspace);expect(data.project_id).toBe(project);
      writes.push(data);
      if(data.action==="create"){
        expect(data.fields).toEqual({name:initial.name,expires_days:90,scopes:["events:read","events:write"]});
        rows=[initial];return route.fulfill({status:201,json:{resource:initial,secret:raw}});
      }
      if(data.action==="rotate"){
        expect(data.id).toBe(original);expect(data.fields).toEqual({confirm_id:original});
        rows=[{...initial,revoked_at:new Date().toISOString()},next];
        return route.fulfill({status:201,json:{resource:next,secret:rotated}});
      }
      if(data.action==="delete"&&data.id===replacement){
        const revoked={...next,revoked_at:new Date().toISOString()};rows=[rows[0],revoked];
        expect(data.fields).toEqual({confirm_id:replacement});
        return route.fulfill({json:{resource:revoked}});
      }
      if(data.action==="delete"&&data.id===original){
        rows=[rows[1]];expect(data.fields).toEqual({confirm_id:original});
        return route.fulfill({status:204});
      }
      throw new Error("Unexpected Testing key mutation");
    }
    if(part==="workspaces")return route.fulfill({json:{user:{id:actor,public_id:actor,email:"fixture@example.invalid",authentication_method:"email_code"},memberships:[{account_id:workspace,account_name:"QA workspace",role:"owner"}],projects:[],capabilities:{}}});
    return route.fulfill({json:{projects:[{id:project,account_id:workspace,name:"QA Test",environment:"testing",is_active:true,role:"owner"}],limit:1}});
  });
  try{
    await page.goto("/dashboard?mode=testing&section=security");
    await expect(page.getByRole("heading",{name:"Authentication & MFA",exact:true})).toBeVisible();
    await expect(page.getByTestId("delivery-security-posture")).toContainText("Simulation only");
    await expect(page.getByText("Loading API keys…",{exact:true})).toBeVisible();
    await expect(page.getByText("No API keys in this environment yet.",{exact:true})).toHaveCount(0);
    first.release();
    await page.getByRole("button",{name:"Create API Key"}).click();
    const modal=page.getByRole("dialog",{name:"Create Scoped API Key"});
    await modal.getByLabel("Key Name").fill(initial.name);
    await modal.getByRole("button",{name:/Permissions \(Scopes\)/}).click();
    await expect(modal.getByRole("checkbox",{name:/Full project access/})).toHaveCount(0);
    await expect(modal.getByRole("checkbox",{name:/destinations:write/})).toHaveCount(0);
    await modal.getByRole("checkbox",{name:/events:read/}).check();
    await modal.getByRole("checkbox",{name:/events:write/}).check();
    await modal.getByRole("button",{name:"Done",exact:true}).click();
    await expect(modal.getByLabel("Expiration").locator("option[value=never]")).toHaveCount(0);
    await modal.getByLabel("Expiration").selectOption("custom");
    await modal.getByLabel("Custom expiration date").fill(new Date(Date.now()+366*86400000).toISOString().slice(0,10));
    await modal.getByRole("button",{name:"Generate Secret Key"}).click();
    await expect(modal.getByRole("alert")).toHaveText("Choose an expiration between 1 and 365 days.");
    expect(writes).toHaveLength(0);
    await modal.getByLabel("Expiration").selectOption("90d");
    await modal.getByRole("button",{name:"Generate Secret Key"}).click();
    await expect(page.getByTestId("one-time-api-key")).toHaveText(raw);
    await expect(page.getByRole("row").filter({hasText:initial.name})).toBeVisible();
    await expect(page.getByText("Refreshing Testing keys…",{exact:true})).toBeVisible();
    await expect(page.getByRole("button",{name:"Create API Key"})).toBeDisabled();
    reread.release();
    await page.reload();
    await expect(page.getByRole("row").filter({hasText:initial.masked_key})).toBeVisible();
    await expect(page.getByText(raw,{exact:true})).toHaveCount(0);
    await page.getByRole("row").filter({hasText:initial.masked_key}).getByRole("button",{name:"Rotate"}).click();
    await page.getByRole("dialog",{name:"Rotate API key"}).getByRole("button",{name:"Confirm Rotation"}).click();
    await expect(page.getByTestId("one-time-api-key")).toHaveText(rotated);
    await expect(page.getByRole("row").filter({hasText:initial.masked_key})).toContainText("Revoked");
    await page.getByRole("button",{name:"Dismiss secret banner"}).click();
    await page.getByRole("row").filter({hasText:next.masked_key}).getByRole("button",{name:"Revoke"}).click();
    await page.getByRole("dialog",{name:"Revoke API key"}).getByRole("button",{name:"Confirm Revocation"}).click();
    await expect(page.getByRole("row").filter({hasText:next.masked_key})).toContainText("Revoked");
    await page.getByRole("row").filter({hasText:initial.masked_key}).getByRole("button",{name:"Delete"}).click();
    await page.getByRole("dialog",{name:"Delete API key"}).getByRole("button",{name:"Confirm Deletion"}).click();
    await expect(page.getByRole("row").filter({hasText:initial.masked_key})).toHaveCount(0);
    expect(writes).toHaveLength(4);expect(production).toBe(0);
    const storage=await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]));
    expect(storage).not.toContain(raw);expect(storage).not.toContain(rotated);
  }finally{first.release();reread.release();}
});

for(const mode of ["legacy","viewer"] as const)test("Testing keys deny mutations for "+mode+" without hiding verified read inventory",async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  let mutations=0;
  const row=key(original,raw,"Read only key",["events:read"],new Date(Date.now()+86400000).toISOString());
  const role=mode==="viewer"?"viewer":"owner";
  await page.route("**/api/dashboard/testing**",route=>{
    const url=new URL(route.request().url());
    if(url.pathname.endsWith("/resources")){
      if(route.request().method()!=="GET"){mutations++;return route.fulfill({status:403});}
      return route.fulfill({json:inventory([row])});
    }
    if(url.searchParams.get("section")==="workspaces")return route.fulfill({json:{user:{id:mode==="legacy"?null:actor,public_id:mode==="legacy"?null:actor,email:"fixture@example.invalid"},memberships:[{account_id:workspace,account_name:"QA workspace",role}],projects:[],capabilities:{}}});
    return route.fulfill({json:{projects:[{id:project,account_id:workspace,name:"QA Test",environment:"testing",is_active:true,role}],limit:1}});
  });
  await page.goto("/dashboard?mode=testing&section=security");
  await expect(page.getByRole("row").filter({hasText:row.masked_key})).toBeVisible();
  await expect(page.getByRole("button",{name:"Create API Key"})).toBeDisabled();
  await expect(page.getByRole("button",{name:"Rotate",exact:true})).toBeDisabled();
  await expect(page.getByRole("button",{name:"Revoke",exact:true})).toBeDisabled();
  expect(mutations).toBe(0);
});


test("mismatched Testing key receipt never exposes its secret",async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  let mutations=0;
  const malformed={...key(original,raw,"Unconfirmed key",["events:write"],new Date(Date.now()+90*86400000).toISOString()),
    project_id:"99999999-9999-4999-8999-999999999999"};
  await page.route("**/api/dashboard/testing**",route=>{
    const url=new URL(route.request().url());
    if(url.pathname.endsWith("/resources")){
      if(route.request().method()==="GET")return route.fulfill({json:inventory([])});
      mutations++;
      expect(route.request().postDataJSON().project_id).toBe(project);
      return route.fulfill({status:201,json:{resource:malformed,secret:raw}});
    }
    if(url.searchParams.get("section")==="workspaces")return route.fulfill({json:{user:{id:actor,public_id:actor,email:"fixture@example.invalid"},memberships:[{account_id:workspace,account_name:"QA workspace",role:"owner"}],projects:[],capabilities:{}}});
    return route.fulfill({json:{projects:[{id:project,account_id:workspace,name:"QA Test",environment:"testing",is_active:true,role:"owner"}],limit:1}});
  });
  await page.goto("/dashboard?mode=testing&section=security");
  await page.getByRole("button",{name:"Create API Key"}).click();
  const modal=page.getByRole("dialog",{name:"Create Scoped API Key"});
  await modal.getByLabel("Key Name").fill("Unconfirmed key");
  await modal.getByRole("button",{name:/Permissions \(Scopes\)/}).click();
  await modal.getByRole("checkbox",{name:/events:write/}).check();
  await modal.getByRole("button",{name:"Done",exact:true}).click();
  await modal.getByRole("button",{name:"Generate Secret Key"}).click();
  await expect(modal.getByRole("alert")).toHaveText("Testing key change could not be confirmed. Refresh the keys before retrying.");
  await expect(page.getByTestId("one-time-api-key")).toHaveCount(0);
  await expect(page.getByText(raw,{exact:true})).toHaveCount(0);
  expect(await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]))).not.toContain(raw);
  expect(mutations).toBe(1);
});
