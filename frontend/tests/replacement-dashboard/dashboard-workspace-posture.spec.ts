import { test, expect } from "@playwright/test";
import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { parseWorkspaceTeam } from "../../src/lib/workspace-team";

const workspace = "11111111-1111-1111-1111-111111111111";
const project = "22222222-2222-2222-2222-222222222222";
const second = "55555555-5555-5555-5555-555555555555";
const owner = "33333333-3333-3333-3333-333333333333";
const viewer = "44444444-4444-4444-4444-444444444444";
const members = [{id:owner,email:"owner@example.invalid",role:"owner"},
  {id:viewer,email:"viewer@example.invalid",role:"viewer"}];

function cookie() {
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET||"replacement-dashboard-test-only-session-secret-123456789";
  const iv=randomBytes(12);
  const seal=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const payload=Buffer.concat([seal.update(JSON.stringify({
    version:1,token:"whrctl_fixture_not_a_real_token",expiresAt:Date.now()+600_000,
  })),seal.final()]);
  return Buffer.concat([iv,seal.getAuthTag(),payload]).toString("base64url");
}

test("workspace receipt emits only scoped counts and validated self MFA", () => {
  const response={account:{id:workspace},role:"owner",can_invite:false,
    members:members.map(row=>({...row,mfa_enabled:true,user_id:"44"})),invitations:[],
    production_project_access:{model:"workspace_membership",project_count:2},
    current_member:{membership_id:owner,authenticator_enabled:false}};
  expect(parseWorkspaceTeam(response, workspace)).toEqual({
    id:workspace,role:"owner",canInvite:false,members,invitations:[],
    productionProjectCount:2,selfMembershipId:owner,selfAuthenticatorEnabled:false,
  });
  const invalid={...response,current_member:{membership_id:viewer,authenticator_enabled:true},
    production_project_access:{model:"unsupported",project_count:1}};
  expect(parseWorkspaceTeam(invalid, workspace)).toEqual({
    id:workspace,role:"owner",canInvite:false,members,invitations:[],
  });
  expect(parseWorkspaceTeam(response, project)).toBeNull();
});

test("workspace and Projects distinguish scoped setup, privacy and Testing", async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const reads:string[]=[];
  const record=(id:string,name:string)=>({id,name,slug:name.toLowerCase(),account_id:workspace,
    account_name:"Workspace",role:"owner",environment:"production",is_active:true});
  await page.route("**/api/dashboard/live**", route=>{
    const q=new URL(route.request().url()).searchParams;
    if(q.get("section")==="security-posture"){
      const id=q.get("project")!; reads.push(id);
      return route.fulfill({json:{project_id:id,environment:"production",policy_version:1,
        public_destination_policy:"required",diagnostic_redaction_policy:"required",
        runtime_verification:id===project?"recent_worker_observation":"not_attested",
        observed_at:id===project?new Date().toISOString():null}});
    }
    if(q.has("section"))return route.fulfill({json:{usage:{allowance:{effective_plan:"free"}}}});
    return route.fulfill({json:{user:{id:12,email:"owner@example.invalid"},capabilities:{},
      memberships:[{account_id:workspace,account_name:"Workspace",role:"owner"}],
      projects:[record(project,"Primary"),record(second,"Secondary")]}});
  });
  await page.route("**/api/dashboard/testing**",route=>{
    const section=new URL(route.request().url()).searchParams.get("section");
    return section === "workspaces" ? route.fulfill({json:{
      user:{id:12,email:"owner@example.invalid"},capabilities:{},
      memberships:[{account_id:workspace,account_name:"Workspace",role:"owner"}],projects:[],
    }}) : route.fulfill({json:{projects:[],limit:1}});
  });
  await page.route("**/api/control/workspaces/"+workspace+"/team",route=>route.fulfill({
    json:{id:workspace,role:"owner",canInvite:false,members,invitations:[],
      productionProjectCount:2,selfMembershipId:owner,selfAuthenticatorEnabled:true},
  }));
  await page.goto("/dashboard?mode=production&section=workspace");
  await expect(page.getByRole("heading",{name:"Organization Profile"})).toBeVisible();
  await expect(page.getByText("Worker recently observed",{exact:true})).toBeVisible();
  await expect(page.getByText("Public receivers · diagnostic redaction",{exact:true})).toBeVisible();
  await expect(page.getByText(/not the whole workspace/)).toBeVisible();
  const ownRow=page.getByRole("row").filter({hasText:"owner@example.invalid"});
  const viewerRow=page.getByRole("row").filter({hasText:"viewer@example.invalid"});
  await expect(ownRow.getByText("2 Production projects",{exact:true})).toBeVisible();
  await expect(ownRow.getByText("TOTP enabled (you)",{exact:true})).toBeVisible();
  await expect(viewerRow.getByText("Private",{exact:true})).toBeVisible();
  await page.locator("nav").getByRole("button",{name:/^Projects/}).click();
  await expect(page.getByText("Active · worker observed",{exact:true})).toBeVisible();
  await page.getByRole("button",{name:/Switch/}).filter({hasText:"Switch →"}).click();
  await expect(page.getByText("Active · no recent observation",{exact:true})).toBeVisible();
  await expect(page.getByText("Active · worker observed",{exact:true})).toHaveCount(0);
  expect(reads).toContain(second);
  const beforeTesting=reads.length;
  await page.goto("/dashboard?mode=testing&section=workspace");
  await expect(page.getByRole("heading",{name:"Organization Profile"})).toBeVisible();
  await expect(page.getByText("Worker recently observed",{exact:true})).toHaveCount(0);
  await expect(page.getByText("Open Production to verify delivery",{exact:true})).toBeVisible();
  expect(reads).toHaveLength(beforeTesting);
});
