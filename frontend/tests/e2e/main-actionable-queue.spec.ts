import {expect,test} from "@playwright/test";
import {boundedDashboardJSON} from "../../src/lib/bounded-dashboard-json";
import {parseActionableQueue} from "../../src/lib/actionable-dead-letter-queue";
const row=(n:number)=>({id:"00000000-0000-4000-8000-"+String(n).padStart(12,"0"),event_type:"failed.fixture",
  destination_name:"receiver",created_at:"2026-12-29T12:00:00Z",delivered_at:null,status:"failed",transport:"http",attempt_count:3,last_http_status:401});
test("canonical actionable queue is complete, bounded and never inferred from history @device-independent",()=>{
  const rows=Array.from({length:25},(_,i)=>row(i+1));
  const receipt={queue:"dead-letter",count:26,next:"ignored",previous:null,results:rows};
  expect(parseActionableQueue(receipt,1)?.count).toBe(26);
  expect(parseActionableQueue(receipt,1)?.hasNext).toBe(true);
  const second={queue:"dead-letter",count:26,next:null,previous:"ignored",results:[row(26)]};
  expect(parseActionableQueue(second,2)?.results[0].id).toBe(row(26).id);
  for(const bad of [{...receipt,queue:undefined},{...receipt,results:rows.slice(1)},{...receipt,results:[...rows.slice(1),rows[1]]},
      {...receipt,next:null},{...receipt,results:[{...rows[0],status:"delivered"},...rows.slice(1)]},
      {...receipt,results:[{...rows[0],transport:"polling"},...rows.slice(1)]}])expect(parseActionableQueue(bad,1)).toBeNull();
  expect(parseActionableQueue(second,3)).toBeNull();
  expect(parseActionableQueue({queue:"dead-letter",count:0,next:null,previous:null,results:[]},1)?.count).toBe(0);
});

test("dashboard JSON rejects declared and streamed oversized receipts before parse @device-independent",async()=>{
  const cap=1024;
  let cancelled=false;
  const tooLarge=new ReadableStream<Uint8Array>({start(controller){controller.enqueue(new Uint8Array(cap+1));},cancel(){cancelled=true;}});
  expect(await boundedDashboardJSON(new Response(tooLarge),cap)).toBeNull();
  expect(cancelled).toBe(true);
  expect(await boundedDashboardJSON(new Response('{"ok":true}',{headers:{"Content-Length":String(cap+1)}}),cap)).toBeNull();
  expect(await boundedDashboardJSON(new Response('{"ok":true}',{headers:{"Content-Length":"bad"}}),cap)).toBeNull();
  expect(await boundedDashboardJSON(new Response(new Uint8Array([0xff])),cap)).toBeNull();
  expect(await boundedDashboardJSON(new Response('{"ok":true}'),cap)).toEqual({ok:true});
});
