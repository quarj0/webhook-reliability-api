import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test, type BrowserContext } from "@playwright/test";

const site = "http://127.0.0.1:3213";
const endpoint = "/api/dashboard/live";
const project = "11111111-1111-4111-8111-111111111111";
const foreign = "33333333-3333-4333-8333-333333333333";
function fixtureSession(scenario: string) {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const data = Buffer.concat([cipher.update(JSON.stringify({
    version:1, token:"whrctl_fixture_preflight_"+scenario+"_"+randomBytes(8).toString("hex"), expiresAt:Date.now()+600_000,
  }),"utf8"),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),data]).toString("base64url");
}
const signedHeaders = (scenario:string) => ({Cookie:"hookstride_web_session="+fixtureSession(scenario)});
async function session(context:BrowserContext, scenario:string) {
  await context.addCookies([{name:"hookstride_web_session",value:fixtureSession(scenario),url:site,httpOnly:true}]);
}

test("signed bootstrap and overview launch independent authenticated preflight reads together", async({request})=>{
  // The actual TLS fixture waits to see both independent preflight requests
  // (all three including /me for bootstrap) before responding. No wall-clock
  // speed assertion or browser network mock can hide a serialized regression.
  const initial=await request.get(endpoint,{headers:signedHeaders("bootstrap")});
  expect(initial.status()).toBe(200);
  expect(initial.headers()["cache-control"]).toContain("no-store");
  expect((await initial.json()).projects.map((p:{id:string})=>p.id)).toEqual([project]);
  const overview=await request.get(endpoint+"?section=overview&project="+project,{headers:signedHeaders("overview")});
  expect(overview.status()).toBe(200);
  expect((await overview.json()).usage.allowance.events_remaining).toBe(37);
});

test("parallel preflight preserves failures and never accesses a project on denial", async({request})=>{
  for(const [scenario,status,target] of [
    ["legacy",409,project],["gate401",401,project],["gate403",403,project],["gate410",410,project],
    ["inventory403",403,project],["inventory410",410,project],["foreign",404,foreign],
  ] as const) {
    const headers=signedHeaders(scenario);
    const result=await request.get(endpoint+"?section=overview&project="+target,{headers});
    expect(result.status(),scenario).toBe(status);
    expect(result.headers()["cache-control"]).toContain("no-store");
    // The isolated backend records any forbidden premature project-resource
    // call and fails the subsequent same-actor profile request if one occurred.
    const audit=await request.get("/api/dashboard/account?page=1",{headers});
    expect(audit.status(),"No premature resource read for "+scenario).toBe(200);
  }
});

for(const width of [1366,390])test("cold navigation loads and warm same-scope reentry avoids duplicate BFF read at "+width,async({page,context})=>{
  await page.setViewportSize({width,height:width===390?844:768});
  await session(context,"navigation");
  const destinationRequests:string[]=[];
  page.on("request",req=>{
    const url=new URL(req.url());
    if(url.pathname===endpoint&&url.searchParams.get("section")==="destinations")destinationRequests.push(url.href);
  });
  await page.goto("/dashboard?mode=production&section=destinations");
  const reveal=async()=>{if(width===390)await page.getByRole("button",{name:"Open navigation menu",exact:true}).click();};
  await reveal();
  await expect(page.locator("aside select").first()).toHaveValue(project);
  const nav=page.locator("aside nav");
  await expect(page.getByText("No outbound destinations yet",{exact:true}).first()).toBeVisible();
  expect(destinationRequests).toHaveLength(1);
  await nav.getByRole("button",{name:/^Overview/}).click();
  await expect(page.getByRole("heading",{name:"Delivery Overview & Telemetry"})).toBeVisible();
  await reveal();await nav.getByRole("button",{name:/^Destinations/}).click();
  await expect(page.getByText("No outbound destinations yet",{exact:true}).first()).toBeVisible();
  expect(destinationRequests).toHaveLength(1);
});


test("mode re-entry waits for a fresh actor receipt before restoring Production resources",async({page,context})=>{
  await session(context,"navigation");
  const a="70ab5928-40d4-4d30-8f20-9f75851fc912",b="71ab5928-40d4-4d30-8f20-9f75851fc912";
  const account="22222222-2222-4222-8222-222222222222";
  const destination="33333333-3333-4333-8333-333333333333";
  let actor=a, waiting=false;let release!:()=>void;
  const barrier=new Promise<void>(resolve=>release=resolve);
  const early:string[]=[];
  await page.route('**/api/dashboard/live**',async r=>{
    const url=new URL(r.request().url()),section=url.searchParams.get('section');
    expect(r.request().method()).toBe('GET');
    if(!section){
      if(actor===b){waiting=true;await barrier;waiting=false;}
      return r.fulfill({json:{user:{id:actor,public_id:actor,email:actor===a?'actor-a@example.invalid':'actor-b@example.invalid'},memberships:[{account_id:account,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:project,account_id:account,account_name:'Fixture Workspace',name:'Shared Project',slug:'shared-project',environment:'production',role:'owner',is_active:true}]}});
    }
    if(waiting)early.push(section);
    expect(url.searchParams.get('project')).toBe(project);
    if(section==='destinations')return r.fulfill({json:{results:[{id:destination,name:actor===a?'Actor A receiver':'Actor B receiver',is_active:true,url:'https://receiver.example.invalid',transport:'http'}],count:1,hasNext:false,hasPrevious:false,capabilities:{}}});
    return r.fulfill({json:{results:[]}});
  });
  try{
    await page.goto('/dashboard?mode=production&section=destinations');
    await expect(page.getByRole('heading',{name:'Actor A receiver',exact:true})).toBeVisible();
    await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
    await expect(page.getByRole('heading',{name:'Actor A receiver',exact:true})).toHaveCount(0);
    actor=b;
    await session(context,"navigation");
    await page.locator('aside').getByRole('button',{name:'Production',exact:true}).click();
    await expect.poll(()=>waiting).toBe(true);
    const loading=page.locator('[role="status"][aria-label="Loading workspace and projects"]');
    await expect(loading).toHaveCount(1);
    await expect(loading.locator('[aria-hidden="true"]').first()).toBeVisible();
    await expect(page.getByRole('heading',{name:'Actor A receiver',exact:true})).toHaveCount(0);
    expect(early).toEqual([]);
    release();
    await expect(page.getByRole('heading',{name:'Actor B receiver',exact:true})).toBeVisible();
    await expect(page.getByRole('heading',{name:'Actor A receiver',exact:true})).toHaveCount(0);
    expect(early).toEqual([]);
  }finally{release();}
});
