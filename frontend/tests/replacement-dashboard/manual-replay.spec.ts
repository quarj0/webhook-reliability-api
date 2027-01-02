import { expect, test } from "@playwright/test";
import { createCipheriv,createHash,randomBytes } from "node:crypto";
import {replayReadinessMessage,parseReplayCapabilities,parseReplayBatch,canonicalPendingReplay,replayStorageScope,storePendingReplay} from "../../src/lib/dashboard-manual-replay";
const project="11111111-1111-1111-1111-111111111111";
const workspace="22222222-2222-2222-2222-222222222222";
const destination="33333333-3333-3333-3333-333333333333";
const failed1="44444444-4444-4444-4444-444444444444",failed2="55555555-5555-5555-5555-555555555555";
const pending="66666666-6666-6666-6666-666666666666";
const accepted="77777777-7777-7777-7777-777777777777";
const polling="99999999-9999-9999-9999-999999999999",unknownTransport="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
const secondAccepted="88888888-8888-8888-8888-888888888888";
const capabilities={runtime:"go",manual_available:true,available:true,included:true,max_batch:25};
function cookie(){
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET||"replacement-dashboard-test-only-session-secret-123456789";
  const iv=randomBytes(12);
  const cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const data=Buffer.concat([cipher.update(JSON.stringify({version:1,token:"whrctl_fixture_not_a_real_token",expiresAt:Date.now()+1800000})),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),data]).toString("base64url");
}
test("dashboard replay requires a confirmed per-item receipt protocol",()=>{
  const legacy={...capabilities,runtime:"django",max_batch:100};
  const confirmed={...legacy,receipt_protocol:"django-v1"};
  expect(parseReplayCapabilities(confirmed)).toEqual(confirmed);
  expect(replayReadinessMessage(confirmed,"developer",false)).toBeNull();
  const disabled=parseReplayCapabilities(legacy);
  expect(disabled).toEqual({...legacy,manual_available:false,available:false});
  expect(parseReplayCapabilities(disabled)).toEqual(disabled);
  expect(replayReadinessMessage(disabled,"owner",true)).toContain("individual replay receipts");
  expect(parseReplayCapabilities({...legacy,included:false})).toBeNull();
  expect(parseReplayCapabilities(capabilities)).toEqual(capabilities);
  expect(parseReplayCapabilities({...capabilities,runtime:"django"})).toBeNull();
  expect(parseReplayCapabilities({...capabilities,manual_available:false})).toBeNull();
  const storageKey=replayStorageScope("12:"+workspace,project,"Production:"+project);
  expect(storageKey).toBe("hookstride:manual-replay:v1:12:"+workspace+":Production:"+project);
  expect(replayStorageScope("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa:"+workspace,project,"Production:"+project)).toBe("hookstride:manual-replay:v1:aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa:"+workspace+":Production:"+project);
  expect(replayStorageScope("fixture@example.invalid:"+workspace,project,"Production:"+project)).toBe("");
  expect(replayStorageScope("12:"+workspace,project,"Testing:"+project)).toBe("");
  const candidate={key:accepted,ids:[failed1,failed2],payload:{secret:"not-for-storage"},billing:{email:"not-for-storage"}};
  expect(canonicalPendingReplay(candidate)).toEqual({key:accepted,ids:[failed1,failed2]});
  expect(canonicalPendingReplay({key:accepted,ids:[failed1,failed1]})).toBeNull();
  const saved=new Map<string,string>();
  storePendingReplay({setItem:(key:string,value:string)=>saved.set(key,value)} as unknown as Storage,storageKey+":bulk",candidate);
  expect(JSON.parse(saved.get(storageKey+":bulk")!)).toEqual({key:accepted,ids:[failed1,failed2]});
  const partial={queued:1,results:[{source_id:failed1,id:accepted,status:201},{source_id:failed2,status:429,code:"EVENT_QUOTA_EXCEEDED"}]};
  expect(parseReplayBatch(partial,[failed1,failed2])).toEqual(partial.results);
  expect(parseReplayBatch({...partial,queued:2},[failed1,failed2])).toBeNull();
  expect(parseReplayBatch(partial,[failed2,failed1])).toBeNull();
});
test("Production replay retries exact IDs across reload, displays partial receipts, and excludes nonterminal deliveries",async({page,context,request})=>{
  const denied=await request.post("/api/dashboard/live",{headers:{origin:"https://unrelated.example"},data:{replay_action:"single"}});
  expect(denied.status()).toBe(403);
  await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const rows=[{id:failed1,status:"failed",transport:"http"},{id:failed2,status:"failed",transport:"http"},{id:pending,status:"pending",transport:"http"},
    {id:unknownTransport,status:"failed"},{id:polling,status:"pending",transport:"polling",polling:{position:"1",consumer_groups:1,polled_groups:1,acknowledged_groups:1,state:"acknowledged"}}].map(row=>({
    ...row,event_type:"payment.succeeded",endpoint:destination,destination_name:"Replay receiver",origin:"api",attempt_count:row.transport==="polling"?0:1,delivered_at:null,created_at:"2026-12-16T12:00:00Z",
  }));
  const legacyRequest="10000000-0000-4000-8000-000000000011";
  const foreignRequest="10000000-0000-4000-8000-000000000012";
  const oldKey=replayStorageScope("12:"+workspace,project,"Production:"+project)+":single:"+failed1;
  const foreignKey=replayStorageScope("10000000-0000-4000-8000-000000000013:"+workspace,project,"Production:"+project)+":single:"+failed1;
  await page.addInitScript(({oldKey,foreignKey,legacyRequest,foreignRequest})=>{
    sessionStorage.setItem(oldKey,legacyRequest);
    sessionStorage.setItem(foreignKey,foreignRequest);
  },{oldKey,foreignKey,legacyRequest,foreignRequest});
  const writes:Array<{replay_action:string;project_id:string;request_id:string;event_ids:string[]}>=[];
  let singleAttempts=0,bulkAttempts=0;
  await page.route("**/api/dashboard/account?*",route=>route.fulfill({status:503,json:{detail:"Unavailable"}}));
  await page.route("**/api/dashboard/live**",async route=>{
    const req=route.request(), section=new URL(req.url()).searchParams.get("section");
    if(req.method()==="POST"){
      const command=req.postDataJSON();writes.push(command);
      expect(command.project_id).toBe(project);
      if(command.replay_action==="single"){
        expect(command.event_ids).toEqual([failed1]);singleAttempts++;
        if(singleAttempts===1)return route.fulfill({status:503,json:{detail:"Unconfirmed"}});
        return route.fulfill({json:{project,request_id:command.request_id,queued:1,results:[{source_id:failed1,id:accepted,status:200}]}});
      }
      expect(command.replay_action).toBe("bulk");
      expect(command.event_ids).toEqual([failed1,failed2]);bulkAttempts++;
      return route.fulfill({json:{project,request_id:command.request_id,queued:bulkAttempts===1?1:2,results:[
        {source_id:failed1,id:accepted,status:bulkAttempts===1?201:200},
        bulkAttempts===1?{source_id:failed2,status:503,code:"REPLAY_UNCONFIRMED"}:{source_id:failed2,id:secondAccepted,status:201},
      ]}});
    }
    if(section==="replay-capabilities")return route.fulfill({json:{project,capabilities}});
    if(section==="dead-letter")return route.fulfill({json:{queue:"dead-letter",project,page:1,count:2,hasNext:false,hasPrevious:false,results:rows.slice(0,2)}});
    if(section==="logs")return route.fulfill({json:{results:rows,count:rows.length,hasNext:false}});
    if(section==="destinations")return route.fulfill({json:{results:[{id:destination,name:"Replay receiver",url:"https://receiver.example.invalid",is_active:true}],count:1,hasNext:false,capabilities:{}}});
    if(section==="sources")return route.fulfill({json:{sources:[],routes:[],capabilities:{}}});
    if(section==="overview")return route.fulfill({json:{usage:{allowance:{effective_plan:"team",events_remaining:37}},metrics:null}});
    if(section)return route.fulfill({json:{}});
    return route.fulfill({json:{user:{id:"70ab5928-40d4-4d30-8f20-9f75851fc912",public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"fixture@example.invalid"},memberships:[{account_id:workspace,account_name:"Fixture",role:"owner"}],projects:[{id:project,account_id:workspace,name:"Project",slug:"project",is_active:true,environment:"production",role:"owner"}],capabilities:{}}});
  });
  await page.goto("/dashboard");
  const nav=page.locator("nav");
  await nav.getByRole("button",{name:/Delivery Inspector/}).click();
  const row=page.getByRole("row").filter({hasText:failed1});
  const blocked=page.getByRole("row").filter({hasText:pending});
  await expect(blocked.getByRole("button",{name:"Replay",exact:true})).toBeDisabled();
  await expect(page.getByRole("row").filter({hasText:polling}).getByText("Polling · Acknowledged")).toBeVisible();
  await expect(page.getByRole("row").filter({hasText:polling}).getByRole("button",{name:"Replay",exact:true})).toHaveCount(0);
  await expect(page.getByRole("row").filter({hasText:unknownTransport}).getByRole("button",{name:"Replay",exact:true})).toBeDisabled();
  await row.getByRole("button",{name:"Replay",exact:true}).click();
  await expect.poll(()=>writes.length).toBe(1);
  expect(writes[0].request_id).not.toBe(legacyRequest);
  expect(writes[0].request_id).not.toBe(foreignRequest);
  await expect(page.getByText("Replay not confirmed",{exact:true})).toBeVisible();
  await page.reload();
  await expect(nav.getByRole("button",{name:/Delivery Inspector/})).toBeVisible();
  await row.getByRole("button",{name:"Replay",exact:true}).click();
  await expect.poll(()=>writes.length).toBe(2);
  expect(writes[0].request_id).toBe(writes[1].request_id);
  await expect(page.getByText("Replay accepted",{exact:true})).toBeVisible();
  await nav.getByRole("button",{name:/DLQ & Auto-Replay/}).click();
  await page.getByRole("button",{name:"Bulk Replay Failed (2)",exact:true}).click();
  await expect(page.getByText(/Not accepted or unconfirmed \(REPLAY_UNCONFIRMED\)/)).toBeVisible();
  await expect(page.getByText(/Accepted — new event/)).toBeVisible();
  await page.reload();
  await expect(nav.getByRole("button",{name:/DLQ & Auto-Replay/})).toBeVisible();
  await page.getByRole("button",{name:"Resume Bulk Replay (2)",exact:true}).click();
  await expect.poll(()=>writes.length).toBe(4);
  expect(writes[2].request_id).toBe(writes[3].request_id);
  await expect(page.getByText(/Accepted — new event/)).toHaveCount(2);
  expect(writes.every(x=>[pending,polling,unknownTransport].every(id=>!x.event_ids.includes(id)))).toBeTruthy();
  await page.route("**/api/dashboard/testing**",route=>{
    expect(route.request().method()).toBe("GET");
    return route.fulfill({status:503,json:{detail:"Testing unavailable."}});
  });
  await page.goto("/dashboard?mode=testing&section=logs");
  await expect(page.getByRole("note").filter({hasText:"Testing is a local simulation"})).toBeVisible();
  await page.getByRole("button",{name:"Replay",exact:true}).first().click();
  expect(writes).toHaveLength(4);
});
