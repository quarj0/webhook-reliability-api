import {expect,test,type BrowserContext} from "@playwright/test";
import {createCipheriv,createHash,randomBytes} from "node:crypto";

const tls="https://127.0.0.1:3215";
const project="11111111-1111-4111-8111-111111111111";
const foreign="55555555-5555-4555-8555-555555555555";
const path="/api/dashboard/live?section=dead-letter&queue=dead-letter&project="+project;
const eventId=(n:number)=>"aaaa0000-0000-4000-8000-"+String(n).padStart(12,"0");
function cookie(scenario:string){
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET||"replacement-dashboard-test-only-session-secret-123456789";
  const iv=randomBytes(12),cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const encrypted=Buffer.concat([cipher.update(JSON.stringify({version:1,token:
    "whrctl_fixture_dlq_"+scenario+"_"+randomBytes(8).toString("hex"),expiresAt:Date.now()+1800000})),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString("base64url");
}
async function session(context:BrowserContext,scenario:string){
  await context.addCookies([{name:"hookstride_web_session",value:cookie(scenario),url:tls,httpOnly:true}]);
}

test("actual BFF requires queue marker, exact scope and failed HTTP rows; ordinary history is unchanged",async({request})=>{
  const get=(scenario:string,url:string)=>request.get(tls+url,{ignoreHTTPSErrors:true,
    headers:{Cookie:"hookstride_web_session="+cookie(scenario)}});
  const page2=await get("live",path+"&page=2");
  expect(page2.status()).toBe(200);
  expect(page2.headers()["cache-control"]).toContain("no-store");
  const value=await page2.json();
  expect(value).toMatchObject({queue:"dead-letter",project,page:2,count:460,hasNext:true,hasPrevious:true});
  expect(value.results.map((row:{id:string})=>row.id)).toEqual(Array.from({length:25},(_,i)=>eventId(i+26)));
  expect((await get("missing",path)).status()).toBe(503);
  expect((await get("wrongrow",path)).status()).toBe(503);
  expect((await get("live",path+"&page=999")).status()).toBe(503);
  expect((await get("live",path.replace(project,foreign))).status()).toBe(404);
  for(const bad of [path.replace("queue=dead-letter","queue=history"),path+"&queue=dead-letter",path+"&status=failed",path+"&page=0"])
    expect((await get("live",bad)).status()).toBe(400);
  expect((await get("live",path.replace("&queue=dead-letter","").replace("section=dead-letter","section=logs"))).status()).toBe(200);
  const history=await (await get("live","/api/dashboard/live?section=logs&project="+project)).json();
  expect(history.queue).toBeUndefined();
  expect(history.results.map((row:{id:string})=>row.id)).toEqual([eventId(999)]);
});

test("overview and loaded DLQ pages use canonical total; accepted bulk does not remove unresolved events",async({browser})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true,viewport:{width:390,height:844}});
  try {
    await session(context,"live");
    const page=await context.newPage();
    const writes:Array<{event_ids:string[];request_id:string}>=[];
    page.on("request",request=>{if(request.method()==="POST"&&new URL(request.url()).pathname==="/api/dashboard/live")writes.push(request.postDataJSON());});
    await page.goto(tls+"/dashboard?mode=production&section=overview");
    await expect(page.locator(".hs-dashboard main")).toBeVisible();
    await expect(page.getByText("0 / 460",{exact:true})).toBeVisible();
    await expect(page.getByText("0 / 999",{exact:true})).toHaveCount(0);
    await page.getByRole("button",{name:"Open navigation menu"}).click();
    await page.locator("nav").getByRole("button",{name:/DLQ & Auto-Replay/}).click();
    await expect(page.getByRole("heading",{name:"Dead Letter Queue & Outage Recovery (460)"})).toBeVisible();
    await expect(page.getByText("Showing 1–25 of 460 actionable deliveries")).toBeVisible();
    await expect(page.getByRole("button",{name:"Previous Page"})).toBeDisabled();
    await expect(page.locator("tbody tr")).toHaveCount(25);
    await expect(page.getByText(eventId(999),{exact:true})).toHaveCount(0);
    await page.getByLabel("Filter this page by event ID").fill(eventId(1));
    await expect(page.locator("tbody tr")).toHaveCount(1);
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (1)",exact:true})).toBeEnabled();
    await page.getByLabel("Filter this page by event ID").clear();
    await page.getByLabel("Select event "+eventId(1)).check();
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (1)",exact:true})).toBeEnabled();
    await page.getByRole("button",{name:"Next Page"}).click();
    await expect(page.getByText("Showing 26–50 of 460 actionable deliveries")).toBeVisible();
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (25)",exact:true})).toBeEnabled();
    await expect(page.getByText(eventId(1),{exact:true})).toHaveCount(0);
    await page.getByRole("button",{name:"Bulk Replay Failed (25)",exact:true}).click();
    await expect(page.getByText(/Accepted — new event/)).toHaveCount(25);
    await expect(page.getByRole("heading",{name:"Dead Letter Queue & Outage Recovery (460)"})).toBeVisible();
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (0)",exact:true})).toBeDisabled();
    await expect(page.getByText(/25 deliveries on this page already have accepted replay requests/)).toBeVisible();
    expect(writes).toHaveLength(1);
    expect(writes[0].event_ids).toEqual(Array.from({length:25},(_,i)=>eventId(i+26)));
    await page.getByRole("button",{name:"Refresh Queue"}).click();
    await expect(page.getByRole("heading",{name:"Dead Letter Queue & Outage Recovery (435)"})).toBeVisible();
    await expect(page.getByText(eventId(26),{exact:true})).toHaveCount(0);
    await expect(page.getByText(eventId(51),{exact:true})).toBeVisible();
    await page.getByRole("button",{name:"Open navigation menu"}).click();
    await page.locator("nav").getByRole("button",{name:/Delivery Inspector/}).click();
    await expect(page.getByText(eventId(999),{exact:true})).toBeVisible();
    await expect(page.getByText(eventId(51),{exact:true})).toHaveCount(0);
    expect(writes).toHaveLength(1);
  } finally {await context.close();}
});

test("missing marker, viewer role and denied refresh fail closed without history fallback",async({browser})=>{
  for(const scenario of ["missing","viewer","denied"]){
    const context=await browser.newContext({ignoreHTTPSErrors:true});
    try {
      await session(context,scenario);
      const page=await context.newPage();
      await page.goto(tls+"/dashboard?mode=production&section=dlq");
      await expect(page.locator(".hs-dashboard main")).toBeVisible();
      if(scenario==="denied"){
        await expect(page.getByRole("heading",{name:"Dead Letter Queue & Outage Recovery (460)"})).toBeVisible();
        await page.getByRole("button",{name:"Refresh Queue"}).click();
      }
      if(scenario==="viewer"){
        await expect(page.getByRole("heading",{name:"Dead Letter Queue & Outage Recovery (460)"})).toBeVisible();
        await expect(page.getByRole("button",{name:"Bulk Replay Failed (25)",exact:true})).toBeDisabled();
      }else{
        await expect(page.getByRole("heading",{name:"Dead Letter Queue & Outage Recovery (—)"})).toBeVisible();
        await expect(page.getByRole("status").filter({hasText:"Dead letter queue unavailable."})).toBeVisible();
        await expect(page.getByText(eventId(1),{exact:true})).toHaveCount(0);
        await expect(page.getByRole("button",{name:"Bulk Replay Failed (0)",exact:true})).toBeDisabled();
      }
      await expect(page.getByText(eventId(999),{exact:true})).toHaveCount(0);
    }finally{await context.close();}
  }
});

test("uncertain bulk keeps exact page IDs and idempotency key after reload even when page resets",async({browser})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  try {
    await session(context,"partial");
    const page=await context.newPage();
    const writes:Array<{event_ids:string[];request_id:string}>=[];
    page.on("request",request=>{if(request.method()==="POST"&&new URL(request.url()).pathname==="/api/dashboard/live")writes.push(request.postDataJSON());});
    await page.goto(tls+"/dashboard?mode=production&section=dlq");
    await page.getByRole("button",{name:"Next Page"}).click();
    await expect(page.getByText("Showing 26–50 of 460 actionable deliveries")).toBeVisible();
    await page.getByRole("button",{name:"Bulk Replay Failed (25)",exact:true}).click();
    await expect(page.getByText(/Not accepted or unconfirmed/)).toHaveCount(24);
    await page.reload();
    await expect(page.getByText("Showing 1–25 of 460 actionable deliveries")).toBeVisible();
    await expect(page.getByText("A bulk replay is awaiting confirmation. Resume the same request ID to avoid charging accepted items again. A new manual replay is metered.",{exact:true})).toBeVisible();
    await page.getByRole("button",{name:"Resume Bulk Replay (25)",exact:true}).click();
    await expect(page.getByText(/Accepted — new event/)).toHaveCount(25);
    expect(writes).toHaveLength(2);
    expect(writes[0].event_ids).toEqual(Array.from({length:25},(_,i)=>eventId(i+26)));
    expect(writes[1]).toEqual(writes[0]);
  } finally {await context.close();}
});

test("late queue pages cannot restore another project's selection or rows",async({browser})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  try {
    await session(context,"switch");
    const page=await context.newPage();
    await page.goto(tls+"/dashboard?mode=production&section=dlq");
    await expect(page.getByText("Showing 1–25 of 460 actionable deliveries")).toBeVisible();
    const pending=page.waitForRequest(req=>req.url().includes("section=dead-letter")&&req.url().includes("page=2"));
    await page.getByRole("button",{name:"Next Page"}).click();
    await pending;
    await page.locator("aside select").selectOption("44444444-4444-4444-8444-444444444444");
    await expect(page.getByText("Showing 1–1 of 1 actionable deliveries")).toBeVisible();
    await expect(page.getByText(eventId(888),{exact:true})).toBeVisible();
    await expect(page.getByText(eventId(26),{exact:true})).toHaveCount(0);
    await expect(page.getByRole("button",{name:"Previous Page"})).toBeDisabled();
    await expect(page.getByRole("button",{name:"Next Page"})).toBeDisabled();
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (1)",exact:true})).toBeDisabled();
  } finally {await context.close();}
});

test("accepted bulk IDs remain protected across page changes and reload; deliberate repeat requires confirmation",async({browser})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  try {
    await session(context,"acceptedhold");
    const page=await context.newPage();
    const writes:Array<{event_ids:string[];request_id:string}>=[];
    page.on("request",request=>{if(request.method()==="POST"&&new URL(request.url()).pathname==="/api/dashboard/live")writes.push(request.postDataJSON());});
    await page.goto(tls+"/dashboard?mode=production&section=dlq");
    await page.getByRole("button",{name:"Next Page"}).click();
    await expect(page.getByText("Showing 26–50 of 460 actionable deliveries")).toBeVisible();
    await page.getByRole("button",{name:"Bulk Replay Failed (25)",exact:true}).click();
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (0)",exact:true})).toBeDisabled();
    await expect(page.getByRole("heading",{name:"Dead Letter Queue & Outage Recovery (460)"})).toBeVisible();
    page.once("dialog",async dialog=>{expect(dialog.message()).toContain("may charge again");await dialog.dismiss();});
    await page.getByRole("row").filter({hasText:eventId(26)}).getByRole("button",{name:"Replay Now"}).click();
    expect(writes).toHaveLength(1);
    await page.getByRole("button",{name:"Previous Page"}).click();
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (25)",exact:true})).toBeEnabled();
    await page.reload();
    await page.getByRole("button",{name:"Next Page"}).click();
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (0)",exact:true})).toBeDisabled();
    const repeat=page.getByRole("button",{name:"Allow another paid replay (may charge again)",exact:true});
    page.once("dialog",async dialog=>{expect(dialog.message()).toContain("may be charged again");await dialog.dismiss();});
    await repeat.click();
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (0)",exact:true})).toBeDisabled();
    expect(writes).toHaveLength(1);
    page.once("dialog",async dialog=>{expect(dialog.message()).toContain("may be charged again");await dialog.accept();});
    await repeat.click();
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (25)",exact:true})).toBeEnabled();
    await page.getByRole("button",{name:"Bulk Replay Failed (25)",exact:true}).click();
    await expect.poll(()=>writes.length).toBe(2);
    expect(writes[1].event_ids).toEqual(writes[0].event_ids);
    expect(writes[1].request_id).not.toBe(writes[0].request_id);
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (0)",exact:true})).toBeDisabled();
  } finally {await context.close();}
});

test("accepted receipt storage failure retains exact idempotent retry instead of permitting another charge",async({browser})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  try {
    await session(context,"acceptedhold");
    const page=await context.newPage();
    await page.addInitScript(()=>{
      const original=Storage.prototype.setItem;let fail=true;
      Storage.prototype.setItem=function(key,value){
        if(fail&&key.endsWith(":accepted-bulk")){fail=false;throw new DOMException("Fixture storage failure","QuotaExceededError");}
        return original.call(this,key,value);
      };
    });
    const writes:Array<{event_ids:string[];request_id:string}>=[];
    page.on("request",request=>{if(request.method()==="POST"&&new URL(request.url()).pathname==="/api/dashboard/live")writes.push(request.postDataJSON());});
    await page.goto(tls+"/dashboard?mode=production&section=dlq");
    await page.getByRole("button",{name:"Next Page"}).click();
    await page.getByRole("button",{name:"Bulk Replay Failed (25)",exact:true}).click();
    await expect(page.getByText("Replay tracking could not be saved in this browser. Resume the same bulk replay request ID to avoid charging accepted items again, or explicitly clear browser tracking for this project. A new manual replay is metered.",{exact:true})).toBeVisible();
    await page.getByRole("button",{name:"Resume Bulk Replay (25)",exact:true}).click();
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (0)",exact:true})).toBeDisabled();
    expect(writes).toHaveLength(2);
    expect(writes[1]).toEqual(writes[0]);
  } finally {await context.close();}
});

test("definitive bulk rejections release the batch and protect accepted items after reload",async({browser})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  try {
    await session(context,"acceptedhold");
    const page=await context.newPage();
    const writes:string[][]=[];
    await page.route("**/api/dashboard/live",async route=>{
      if(route.request().method()!=="POST")return route.continue();
      const body=route.request().postDataJSON();
      const ids:string[]=body.event_ids;
      writes.push(ids);
      const results=ids.map((source_id,i)=>i===0
        ? {source_id,status:201,id:eventId(2000+writes.length)}
        : {source_id,status:409,code:"EVENT_NOT_REPLAYABLE"});
      await route.fulfill({json:{project,request_id:body.request_id,queued:1,results}});
    });
    await page.goto(tls+"/dashboard?mode=production&section=dlq");
    await page.getByRole("button",{name:"Bulk Replay Failed (25)",exact:true}).click();
    await expect(page.getByText(/Rejected — This event is no longer eligible/)).toHaveCount(24);
    await expect(page.getByText(/A bulk replay is awaiting confirmation/)).toHaveCount(0);
    await expect(page.getByRole("button",{name:"Bulk Replay Failed (24)",exact:true})).toBeEnabled();
    await page.reload();
    await page.getByRole("button",{name:"Bulk Replay Failed (24)",exact:true}).click();
    await expect.poll(()=>writes.length).toBe(2);
    expect(writes[1]).toEqual(writes[0].slice(1));
  } finally {await context.close();}
});
