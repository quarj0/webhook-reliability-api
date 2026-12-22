import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test, type BrowserContext } from "@playwright/test";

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



const ticketId="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const reference="HS-ABCDEF123456";
const accountHeader="x-hookstride-support-context";
const identity={user:{id:12,email:"fixture@example.invalid"},capabilities:{},
  memberships:[{account_id:workspaceId,account_name:"Support fixture workspace",role:"viewer"}],projects:[]};

for(const mode of ["production","testing"] as const){
  test("signed "+mode+" Support uses one real account widget with no project context",async ({page,context})=>{
    if(mode==="testing")await page.setViewportSize({width:390,height:844});
    await dashboardSession(context);
    await page.addInitScript(id=>sessionStorage.setItem("hookstride:support:selected-project",id),production);
    const supportReads:string[]=[];
    const handoffs:unknown[]=[];
    await page.route("**/api/dashboard/live**",r=>r.fulfill({json:identity}));
    await page.route("**/api/dashboard/testing**",r=>{
      const params=new URL(r.request().url()).searchParams;
      return r.fulfill({json:params.get("section")==="workspaces"?identity:{projects:[],limit:1}});
    });
    await page.route("**/api/support/**",r=>{
      const req=r.request(),u=new URL(req.url());
      supportReads.push(u.pathname);
      expect(u.searchParams.has("project_id")).toBe(false);
      if(u.pathname==="/api/support/human")return r.fulfill({json:{inbox_version:1,unread_count:0,accepts_inbox_tickets:true}});
      if(u.pathname==="/api/support/projects")return r.fulfill({status:500,json:{}});
      expect(req.headers()[accountHeader]).toBe("account");
      if(req.method()==="GET")return r.fulfill({json:{messages:[]}});
      expect(u.pathname).toBe("/api/support/ai");
      const body=req.postDataJSON();
      expect(body).toEqual({message:"Talk to a person",handoff_request_id:expect.any(String)});
      handoffs.push(body);
      return r.fulfill({contentType:"text/event-stream",body:"event: action\ndata: "+JSON.stringify({
        kind:"human_handoff",ticket_id:ticketId,reference,status:"open",assigned:false,
      })+"\n\n"});
    });
    await page.goto("/dashboard?mode="+mode+"&section=support&support_project_id="+production);
    await expect(page.getByRole("heading",{name:"Account support",exact:true})).toBeVisible();
    await expect(page.getByRole("button",{name:"Open Hookstride Support"})).toHaveCount(1);
    await page.getByRole("button",{name:"Contact support",exact:true}).click();
    const dialog=page.getByRole("dialog",{name:"Hookstride Support"});
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole("button",{name:/Choose a project/})).toHaveCount(0);
    expect(handoffs).toEqual([]);
    await dialog.getByLabel("Your support question").fill("Talk to a human");
    await dialog.getByRole("button",{name:"Send question"}).click();
    await expect(dialog.getByText("Ticket "+reference+" is queued",{exact:false})).toBeVisible();
    await expect(dialog.getByText("No agent has joined this chat yet.",{exact:false})).toBeVisible();
    expect(handoffs).toHaveLength(1);
    expect(supportReads).not.toContain("/api/support/projects");
  });
}

test("signed-account support never falls through to guest when a cookie is missing",async ({request})=>{
  const headers={origin:site,"content-type":"application/json",[accountHeader]:"account"};
  const ai=await request.get(site+"/api/support/ai",{headers});
  expect(ai.status()).toBe(401);
  expect(ai.headers()["cache-control"]).toContain("no-store");
  const ticket=await request.post(site+"/api/support/tickets",{headers,data:{
    subject:"Fixture support request",description:"Do not create a real support ticket from an expired account session.",
    category:"other",inbox_version:1,
  }});
  expect(ticket.status()).toBe(401);
  expect(ticket.headers()["cache-control"]).toContain("no-store");
});

test("account requests reject an explicitly supplied project instead of relaying it",async ({context})=>{
  await dashboardSession(context);
  const headers={origin:site,"content-type":"application/json",[accountHeader]:"account"};
  const ai=await context.request.get(site+"/api/support/ai?project_id="+production,{headers});
  expect(ai.status()).toBe(403);
  expect(ai.headers()["cache-control"]).toContain("no-store");
  const ticket=await context.request.post(site+"/api/support/tickets",{headers,data:{
    subject:"Fixture support request",description:"Account support must not relay an explicit project selection.",
    category:"other",inbox_version:1,project_id:production,
  }});
  expect(ticket.status()).toBe(403);
});
