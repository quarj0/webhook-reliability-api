import {test, expect} from "@playwright/test";
import {createCipheriv, createHash, randomBytes} from "node:crypto";
import {formatInspectorJson} from "../../src/lib/inspector-json-display";

const project = "11111111-1111-1111-1111-111111111111";
const workspace = "22222222-2222-2222-2222-222222222222";
const destination = "33333333-3333-4333-8333-333333333333";
const origin = "http://127.0.0.1:3213";

function fixtureCookie() {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const plaintext = JSON.stringify({version:1,token:"whrctl_fixture_not_a_real_token",expiresAt:Date.now()+30*60_000});
  const body = Buffer.concat([cipher.update(plaintext,"utf8"),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),body]).toString("base64url");
}

const longValue = "x".repeat(1500);
const raw = '{"id":9007199254740993,"duplicate":1,"duplicate":2,"nested":{"items":[{"value":1.20e+3,"token":"[REDACTED]"},null,[],{}],"escaped":"a\\\"b\\\\c\\u0061","long":"' + longValue + '"}}';
const expected = '{\n  "id": 9007199254740993,\n  "duplicate": 1,\n  "duplicate": 2,\n  "nested": {\n    "items": [\n      {\n        "value": 1.20e+3,\n        "token": "[REDACTED]"\n      },\n      null,\n      [],\n      {}\n    ],\n    "escaped": "a\\\"b\\\\c\\u0061",\n    "long": "' + longValue + '"\n  }\n}';

test("display formatting preserves raw JSON lexical values and bounds pathological input", () => {
  expect(formatInspectorJson(raw)).toBe(expected);
  expect(formatInspectorJson(' [ " spaces  [ ],:{} " , -0 , 1e-999, true, null ] ')).toBe(
    '[\n  " spaces  [ ],:{} ",\n  -0,\n  1e-999,\n  true,\n  null\n]');
  expect(formatInspectorJson("null")).toBe("null");
  expect(formatInspectorJson('{"incomplete":[')).toBe('{"incomplete":[');
  const oversized = '"' + "z".repeat(262144) + '"';
  expect(formatInspectorJson(oversized)).toBe(oversized);
  const deep = "[".repeat(129) + "null" + "]".repeat(129);
  expect(formatInspectorJson(deep)).toBe(deep);
});

const fixtures = [
  {id:"88888888-8888-4888-8888-888888888881", payload:raw},
  {id:"88888888-8888-4888-8888-888888888882", payload:'{"truncated":"' + longValue},
  {id:"88888888-8888-4888-8888-888888888883", payload:"null"},
  {id:"88888888-8888-4888-8888-888888888884", payload:null},
  {id:"88888888-8888-4888-8888-888888888885", payload:null, denied:true},
];
const events = fixtures.map((item, index) => ({id:item.id,event_type:"fixture.payload."+index,endpoint:destination,
  destination_name:"Fixture Receiver",status:"delivered",transport:"http",origin:"api",attempt_count:1,
  idempotency_key:"fixture-idempotency-"+index,last_http_status:200,last_receiver_response_ms:15,
  payload_preview:'{"token":"[REDACTED]"}',created_at:"2026-12-27T12:00:00Z"}));

for (const [label, width, height, colorScheme] of [
  ["desktop dark",1366,768,"dark"],
  ["mobile light",375,812,"light"],
] as const) {
  test("mounted Delivery Inspector wraps and copies exact retained JSON on "+label, async ({page,context}) => {
    await page.setViewportSize({width,height});
    await page.emulateMedia({colorScheme});
    await context.grantPermissions(["clipboard-read","clipboard-write"],{origin});
    await context.addCookies([{name:"hookstride_web_session",value:fixtureCookie(),url:origin,httpOnly:true}]);
    const reads:string[] = [];
    const writes:string[] = [];
    await page.route("**/api/dashboard/delivery-stream**",route=>route.fulfill({status:204}));
    await page.route("**/api/dashboard/live**",async route=>{
      const req=route.request(),url=new URL(req.url()),section=url.searchParams.get("section");
      if(req.method()!=="GET"){
        writes.push(req.method()); return route.fulfill({status:400,json:{detail:"Unexpected mutation"}});
      }
      if(section==="logs")return route.fulfill({json:{results:events,count:events.length,page:1,hasNext:false,hasPrevious:false}});
      if(section==="event-detail"){
        expect(url.searchParams.get("project")).toBe(project);
        const id=url.searchParams.get("event");reads.push(id??"");
        const item=fixtures.find(row=>row.id===id);
        if(!item||item.denied)return route.fulfill({status:403,json:{detail:"Unavailable"}});
        return route.fulfill({json:{event:events.find(row=>row.id===id),payload_json:item.payload,
          attempts:[{attempt_number:1,status_code:200,duration_ms:15,receiver_response_ms:15,
            created_at:"2026-12-27T12:00:01Z",request_headers:{"Content-Type":"application/json"}}]}});
      }
      if(section==="destinations")return route.fulfill({json:{results:[{id:destination,name:"Fixture Receiver",url:"https://receiver.example.invalid",is_active:true}],count:1,page:1,hasNext:false,hasPrevious:false,capabilities:{}}});
      if(section)return route.fulfill({json:{usage:{allowance:{effective_plan:"team",events_remaining:37}},metrics:null}});
      return route.fulfill({json:{user:{id:"70ab5928-40d4-4d30-8f20-9f75851fc912",public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"fixture@example.invalid",first_name:"Fixture",last_name:"User"},capabilities:{create:true,deletion:true},memberships:[{account_id:workspace,account_name:"Fixture",role:"owner"}],projects:[{id:project,account_id:workspace,account_name:"Fixture",name:"Production",slug:"production",environment:"production",role:"owner",is_active:true}]}});
    });
    await page.goto("/dashboard?mode=production&section=logs");
    await expect(page.getByRole("heading",{name:"Delivery Inspector",exact:true})).toBeVisible();
    const pre=page.getByTestId("inspector-payload");
    const copy=page.getByRole("button",{name:/^(Copy Payload|Copied)$/});
    const assertWrapped=async()=>{
      await pre.scrollIntoViewIfNeeded();
      const layout=await pre.evaluate(node=>{
        const css=getComputedStyle(node), rect=node.getBoundingClientRect();
        return {fits:node.scrollWidth<=node.clientWidth+1 && rect.left>=0 && rect.right<=innerWidth+1,
          whitespace:css.whiteSpace,wrap:css.overflowWrap};
      });
      expect(layout).toEqual({fits:true,whitespace:"pre-wrap",wrap:"anywhere"});
    };
    for (const [index,item] of fixtures.entries()) {
      const row=page.getByRole("row").filter({hasText:item.id});
      await expect(row).toBeVisible();
      await row.click();
      await expect(pre).toBeVisible();
      await expect.poll(()=>reads.includes(item.id)).toBe(true);
      if(index===0) {
        await expect.poll(()=>pre.textContent()).toBe(expected);
        await assertWrapped();
        await copy.click();
        await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(raw);
      } else if(index===1) {
        await expect.poll(()=>pre.textContent()).toBe(item.payload);
        await assertWrapped();
        await copy.click();
        await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(item.payload);
      } else if(index===2) {
        await expect(pre).toHaveText("null");
        await copy.click();
        await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe("null");
      } else {
        await expect(pre).toHaveText(item.denied?"Event detail unavailable or loading.":"Payload unavailable.");
        await expect(copy).toBeDisabled();
        expect(await page.evaluate(()=>navigator.clipboard.readText())).toBe("null");
      }
      await page.keyboard.press("Escape");
      await expect(pre).toHaveCount(0);
    }
    expect(writes).toEqual([]);
  });
}
