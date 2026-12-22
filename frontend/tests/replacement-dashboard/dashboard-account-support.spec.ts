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
const ticket={id:ticketId,reference,subject:"Queued account request",status:"open",assigned:false,
  updated_at:"2026-12-21T01:00:00Z",email_required:false,unread:false,satisfaction:null,description:"",
  transcript:[],messages:[],next_page:null,last_staff_message_id:null};
function queuedStream(queuedId = ticketId) {
  return {contentType:"text/event-stream",body:"event: action\ndata: "+JSON.stringify({
    kind:"human_handoff",ticket_id:queuedId,reference,status:"open",assigned:false,
  })+"\n\n"};
}
const identity={user:{id:"70ab5928-40d4-4d30-8f20-9f75851fc912",public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"fixture@example.invalid"},capabilities:{},
  memberships:[{account_id:workspaceId,account_name:"Support fixture workspace",role:"viewer"}],projects:[]};

for(const mode of ["production","testing"] as const){
  test("signed "+mode+" Support uses one real account widget with no project context",async ({page,context})=>{
    if(mode==="testing")await page.setViewportSize({width:390,height:844});
    await dashboardSession(context);
    const oldRequest="10000000-0000-4000-8000-000000000001";
    const foreignRequest="10000000-0000-4000-8000-000000000002";
    await page.addInitScript(({project,oldRequest,foreignRequest})=>{
      sessionStorage.setItem("hookstride:support:selected-project",project);
      sessionStorage.setItem("hookstride:support:pending-account-handoff:12",JSON.stringify({id:oldRequest}));
      sessionStorage.setItem("hookstride:support:pending-account-handoff:v2:10000000-0000-4000-8000-000000000003",JSON.stringify({id:foreignRequest}));
    },{project:production,oldRequest,foreignRequest});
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
      if(u.pathname==="/api/support/human"){
        if(u.searchParams.has("ticket")){
          expect(u.searchParams.get("ticket")).toBe(ticketId);
          return r.fulfill({json:ticket});
        }
        return r.fulfill({json:{unread_count:0}});
      }
      if(u.pathname==="/api/support/projects")return r.fulfill({status:500,json:{}});
      expect(req.headers()[accountHeader]).toBe("account");
      if(req.method()==="GET")return r.fulfill({json:{messages:[]}});
      expect(u.pathname).toBe("/api/support/ai");
      const body=req.postDataJSON();
      expect(body).toEqual({message:"Talk to a person",handoff_request_id:expect.any(String)});
      expect(body.handoff_request_id).not.toBe(oldRequest);
      expect(body.handoff_request_id).not.toBe(foreignRequest);
      handoffs.push(body);
      return r.fulfill(queuedStream());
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
    await expect(dialog.getByText(reference,{exact:true})).toBeVisible();
    await expect(dialog.getByText("Waiting for a support agent.",{exact:true})).toBeVisible();
    expect(handoffs).toHaveLength(1);
    expect(supportReads).not.toContain("/api/support/projects");
  });
}

test("signed-account support never falls through to guest when a cookie is missing",async ({request})=>{
  // The production-mode Next fixture listens on loopback HTTP; the
  // origin guard still requires a secure, exact matching host.
  const headers={origin:"https://"+new URL(site).host,"content-type":"application/json",[accountHeader]:"account"};
  const ai=await request.get(site+"/api/support/ai",{headers});
  expect(ai.status()).toBe(401);
  expect(ai.headers()["cache-control"]).toContain("no-store");
  const ticket=await request.post(site+"/api/support/tickets",{headers,data:{
    subject:"Fixture support request",description:"Do not create a real support ticket from an expired account session.",
    category:"other",inbox_version:1,
  }});
  expect(ticket.status()).toBe(401);
  expect(await ticket.json()).toEqual({detail:"Sign in again to use account support."});
  expect(ticket.headers()["cache-control"]).toContain("no-store");
});

test("account requests reject an explicitly supplied project instead of relaying it",async ({context})=>{
  await dashboardSession(context);
  // The production-mode Next fixture listens on loopback HTTP; the
  // origin guard still requires a secure, exact matching host.
  const headers={origin:"https://"+new URL(site).host,"content-type":"application/json",[accountHeader]:"account"};
  const ai=await context.request.get(site+"/api/support/ai?project_id="+production,{headers});
  expect(ai.status()).toBe(403);
  expect(ai.headers()["cache-control"]).toContain("no-store");
  const ticket=await context.request.post(site+"/api/support/tickets",{headers,data:{
    subject:"Fixture support request",description:"Account support must not relay an explicit project selection.",
    category:"other",inbox_version:1,project_id:production,
  }});
  expect(ticket.status()).toBe(403);
  expect(await ticket.json()).toEqual({detail:"Account support does not include project context."});
});

test("navigation preserves a lost handoff request and clears only the verified closed ticket",async ({page,context})=>{
  await dashboardSession(context);
  await page.route("**/api/dashboard/live**",r=>r.fulfill({json:identity}));
  const attempts:{handoff_request_id:string;conversation:string}[]=[];
  let closed=false;
  const nextTicketId="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
  await page.route("**/api/support/**", r=>{
    const req=r.request(),u=new URL(req.url());
    if(u.pathname==="/api/support/human"){
      const selected=u.searchParams.get("ticket");
      return r.fulfill({json:selected===ticketId?{...ticket,status:closed?"closed":"open"}:
        selected===nextTicketId?{...ticket,id:nextTicketId}:{unread_count:0}});
    }
    if(req.method()==="GET")return r.fulfill({json:{
      conversation:attempts.length ? "another-account-conversation" : "bound-account-conversation",
      messages:[{id:"prior",role:"user",content:"Prior account message"}],
      // The deployed AI history receipt only reports an active ticket, never a closed one.
      human_ticket_id:null,
    }});
    attempts.push(req.postDataJSON());
    return attempts.length===1?r.fulfill({status:503,json:{detail:"Receipt interrupted."}}):
      r.fulfill(queuedStream(attempts.length===3?nextTicketId:ticketId));
  });
  for(const initial of [true,false]){
    await page.goto("/dashboard?mode=production&section=support");
    await page.getByRole("button",{name:"Contact support",exact:true}).click();
    const chat=page.getByRole("dialog",{name:"Hookstride Support"});
    await expect(chat.getByText("Prior account message",{exact:true})).toBeVisible();
    await chat.getByLabel("Your support question").fill("Talk to a human");
    await chat.getByRole("button",{name:"Send question"}).click();
    if(initial) {
      await expect(chat.getByRole("button",{name:"Retry handoff"})).toBeVisible();
      await page.goto("/dashboard?mode=production&section=projects");
    } else {
      await expect(chat.getByText("Waiting for a support agent.",{exact:true})).toBeVisible();
    }
  }
  expect(attempts).toHaveLength(2);
  expect(attempts[0].conversation).toBe("bound-account-conversation");
  expect(attempts[1]).toEqual(attempts[0]);
  closed=true;
  await page.goto("/dashboard?mode=production&section=projects");
  await page.goto("/dashboard?mode=production&section=support");
  await page.getByRole("button",{name:"Contact support",exact:true}).click();
  const chat=page.getByRole("dialog",{name:"Hookstride Support"});
  await expect(chat.getByText("This support request is closed or resolved.",{exact:true})).toBeVisible();
  await chat.getByRole("button",{name:"Back to AI support",exact:false}).click();
  await chat.getByLabel("Your support question").fill("Talk to a human");
  await chat.getByRole("button",{name:"Send question"}).click();
  await expect(chat.getByText("Waiting for a support agent.",{exact:true})).toBeVisible();
  expect(attempts).toHaveLength(3);
  expect(attempts[2].handoff_request_id).not.toBe(attempts[0].handoff_request_id);
});


test("missing public account actor cannot open or reuse account handoff storage",async({page,context})=>{
  await dashboardSession(context);
  await page.route("**/api/dashboard/live**",r=>r.fulfill({json:{...identity,user:{id:null,public_id:null,email:"fixture@example.invalid"}}}));
  let requests=0;
  await page.route("**/api/support/**",r=>{requests++;return r.fulfill({status:500,json:{}});});
  await page.goto("/dashboard?mode=production&section=support");
  await expect(page.getByText("Account support could not verify this session.")).toBeVisible();
  await expect(page.getByRole("button",{name:"Contact support",exact:true})).toHaveCount(0);
  expect(requests).toBe(0);
});
