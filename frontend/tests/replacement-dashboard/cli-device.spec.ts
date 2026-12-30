import {test,expect} from "@playwright/test";
import {createCipheriv,createHash,randomBytes} from "node:crypto";
import {authenticatedReturnDestination,signInDestination} from "../../src/lib/support-ticket";
const workspace="11111111-1111-4111-8111-111111111111";
const actor="22222222-2222-4222-8222-222222222222";
const project="33333333-3333-4333-8333-333333333333";
const code="ABCD-EFGH";
function cookie(){
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET||"replacement-dashboard-test-only-session-secret-123456789";
  const iv=randomBytes(12),cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const body=Buffer.concat([cipher.update(JSON.stringify({version:1,token:"whrctl_fixture_not_a_real_token",expiresAt:Date.now()+600000})),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),body]).toString("base64url");
}
test("only the exact clean CLI verification path survives ordinary sign-in and MFA",()=>{
  expect(authenticatedReturnDestination("/cli/authorize")).toBe("/cli/authorize");
  expect(signInDestination("/cli/authorize")).toBe("/cli/authorize");
  for(const path of ["/cli/authorize?user_code=ABCD-EFGH","/cli/authorize#fragment","//attacker.invalid/cli/authorize","https://attacker.invalid/cli/authorize","/cli/authorize/","/cli/authorize%3Fcode=ABCD-EFGH"]){
    expect(authenticatedReturnDestination(path)).toBeNull();expect(signInDestination(path)).toBe("/dashboard");
  }
});
test("CLI approval requires manual code, explicit workspace and confirmation; no browser credential",async({page,context})=>{
  await page.goto("/cli/authorize");
  await expect(page.getByRole("heading",{name:"Sign in to continue"})).toBeVisible();
  await expect(page.getByRole("link",{name:"Sign in",exact:true})).toHaveAttribute("href","/login?next=%2Fcli%2Fauthorize");
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const requests:unknown[]=[];
  await page.route("**/api/cli/device/inspect",async route=>{
    requests.push(route.request().postDataJSON());
    await route.fulfill({json:{user_code:code,expires_at:new Date(Date.now()+500000).toISOString(),actor:{id:actor,email:"fixture@example.invalid"},workspaces:[{id:workspace,name:"Fixture Workspace",role:"developer"}],permission:"workspace_project_management"}});
  });
  await page.route("**/api/cli/device/decide",async route=>{
    requests.push(route.request().postDataJSON());await route.fulfill({status:204});
  });
  await page.setViewportSize({width:375,height:667});
  await page.emulateMedia({colorScheme:"light"});
  await page.reload();
  await page.getByLabel("Device code").fill(code);await page.getByRole("button",{name:"Continue",exact:true}).click();
  await expect(page.getByRole("heading",{name:"Approve CLI access?"})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await expect(page.getByText("Approving as fixture@example.invalid.",{exact:false})).toBeVisible();
  await expect(page.getByRole("button",{name:"Approve CLI access"})).toBeDisabled();
  await page.getByLabel("Choose a workspace").selectOption(workspace);
  await page.getByRole("button",{name:"Approve CLI access"}).click();
  await expect(page.getByRole("heading",{name:"CLI access approved"})).toBeVisible();
  expect(requests).toEqual([{user_code:code},{user_code:code,decision:"approve",workspace_id:workspace}]);
  expect(page.url()).not.toContain(code);
  expect(await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]))).not.toContain(code);
  await expect(page.getByText(code,{exact:false})).toHaveCount(0);
});

test("CLI denial/failure never repeats or promises success, and clears code",async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  let issue=403;const requests:unknown[]=[];
  await page.route("**/api/cli/device/inspect",async route=>{
    if(issue)return route.fulfill({status:issue,json:{detail:"fixture denied"}});
    return route.fulfill({json:{user_code:code,actor:{id:actor,email:"fixture@example.invalid"},workspaces:[{id:workspace,name:"Fixture Workspace",role:"viewer"}],expires_at:new Date(Date.now()+500000).toISOString(),permission:"workspace_project_management"}});
  });
  let uncertain=true;
  await page.route("**/api/cli/device/decide",async route=>{
    requests.push(route.request().postDataJSON());
    await route.fulfill(uncertain?{status:503,json:{detail:"unavailable"}}:{status:204});
  });
  await page.goto("/cli/authorize");
  await page.getByLabel("Device code").fill(code);await page.getByRole("button",{name:"Continue",exact:true}).click();
  await expect(page.getByRole("region",{name:"CLI authorization"}).getByRole("alert")).toContainText("authenticator");
  await expect(page.getByLabel("Device code")).toHaveValue("");
  expect(requests).toEqual([]);
  issue=0;await page.getByLabel("Device code").fill(code);await page.getByRole("button",{name:"Continue",exact:true}).click();
  await page.getByRole("button",{name:"Deny request"}).click();
  await expect(page.getByRole("heading",{name:"Authorization not confirmed"})).toBeVisible();
  await expect(page.getByRole("button",{name:"Deny request"})).toHaveCount(0);
  expect(requests).toEqual([{user_code:code,decision:"deny"}]);
  uncertain=false;await page.reload();
  await page.getByLabel("Device code").fill(code);await page.getByRole("button",{name:"Continue",exact:true}).click();
  await page.getByRole("button",{name:"Deny request"}).click();
  await expect(page.getByRole("heading",{name:"Request denied"})).toBeVisible();
  expect(requests).toEqual([{user_code:code,decision:"deny"},{user_code:code,decision:"deny"}]);
});
test("management token list accurately distinguishes missing MFA, outage and authorized masked rows",async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  await page.route("**/api/dashboard/live**",async route=>{
    const url=new URL(route.request().url());
    if(url.searchParams.get("section")==="security")return route.fulfill({json:{keys:[],catalog:null,canManage:true,create:false,edit:false,remove:false,inboundMtls:false}});
    if(url.searchParams.has("section"))return route.fulfill({json:{usage:{allowance:{effective_plan:"team",events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:12,public_id:actor,email:"fixture@example.invalid"},capabilities:{},memberships:[{account_id:workspace,account_name:"Fixture Workspace",role:"owner"}],projects:[{id:project,account_id:workspace,account_name:"Fixture Workspace",name:"Backend Project",environment:"production",role:"owner",is_active:true}]}});
  });
  let receipt=403;
  await page.route("**/api/control/security/management-tokens?**",async route=>{
    return receipt===200?route.fulfill({json:{tokens:[{id:workspace,name:"Existing automation",masked_token:"whrctl_0123456789abcdef_...abcd",status:"active",created_at:"2026-12-21T00:00:00Z",last_used_at:null,expires_at:"2027-01-21T00:00:00Z",revoked_at:null}],has_more:false,next_page:null}}):
      route.fulfill({status:receipt,json:{detail:"fixture failure"}});
  });
  await page.goto("/dashboard?mode=production&section=security");
  const details=page.locator("details").filter({hasText:"Account management tokens"});
  await details.locator("summary").click();
  await expect(details.getByRole("alert")).toContainText("MFA-verified sign-in");
  await expect(details.getByRole("button",{name:"Create token"})).toHaveCount(0);
  await expect(details.getByText("No management tokens.")).toHaveCount(0);
  receipt=503;await page.reload();await details.locator("summary").click();
  await expect(details.getByRole("alert")).toContainText("temporarily unavailable");
  await expect(details.getByRole("button",{name:"Create token"})).toHaveCount(0);
  receipt=200;await details.getByRole("button",{name:"Refresh"}).click();
  await expect(details.getByText("Existing automation")).toBeVisible();
  await expect(details.getByText("whrctl_0123456789abcdef_...abcd")).toBeVisible();
  await expect(details.getByRole("button",{name:"Create token"})).toBeEnabled();
  await expect(details.getByRole("button",{name:"Revoke"})).toBeEnabled();
});
