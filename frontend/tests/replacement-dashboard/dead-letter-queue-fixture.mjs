// Test-only signed BFF peer. Never contacts a live queue or replay endpoint.
const project="11111111-1111-4111-8111-111111111111";
const second="44444444-4444-4444-8444-444444444444";
const workspace="22222222-2222-4222-8222-222222222222";
const destination="33333333-3333-4333-8333-333333333333";
const root="/control/v2/projects/"+project+"/";
const states=new Map();
const eventId=n=>"aaaa0000-0000-4000-8000-"+String(n).padStart(12,"0");
const event=n=>({id:eventId(n),endpoint:destination,destination_name:"Queue fixture receiver",event_type:"queue.fixture",
  status:"failed",transport:"http",attempt_count:3,last_http_status:503,created_at:"2026-12-29T00:00:00Z",
  delivered_at:null,origin:"api",last_error:"Fixture only"});
const historical={...event(999),status:"delivered",event_type:"history.fixture",delivered_at:"2026-12-29T00:00:01Z"};
const caps={runtime:"go",manual_available:true,available:true,included:true,max_batch:25};
const send=(res,status,data,headers={})=>{if(!res.destroyed&&!res.writableEnded){res.writeHead(status,headers);res.end(JSON.stringify(data));}};
export async function deadLetterQueueFixture(req,res){
  const match=/^Bearer whrctl_fixture_dlq_(live|missing|wrongrow|viewer|denied|partial|switch|acceptedhold|history)_([a-f0-9]{16})$/.exec(req.headers.authorization??"");
  if(!match)return false;
  const [token,scenario]=match;
  if(!states.has(token))states.set(token,{queueReads:0,afterReads:0,accepted:new Set(),pending:null,lastRequest:null,completed:0});
  const state=states.get(token),url=new URL(req.url,"https://fixture.invalid");
  const role=scenario==="viewer"?"viewer":"owner";
  if(req.method==="GET"&&url.pathname==="/control/v2/me/"){
    send(res,200,{user:{id:12,public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"dlq.fixture@example.invalid",first_name:"Queue",last_name:"Fixture"},
      memberships:[{account_id:workspace,account_name:"Queue workspace",role}]});return true;
  }
  if(req.method==="GET"&&url.pathname==="/control/v2/projects/"){
    if(url.searchParams.get("environment")!=="production"){send(res,400,{});return true;}
    const rows=[{id:project,account_id:workspace,account_name:"Queue workspace",name:"Queue project",slug:"queue-project",environment:"production",role,is_active:true}];
    if(scenario==="switch")rows.push({...rows[0],id:second,name:"Second project",slug:"second-project"});
    send(res,200,rows,{"X-Hookstride-Project-Environment":"v1:production"});return true;
  }
  if(req.method==="OPTIONS"){send(res,200,{},{"Allow":"GET, POST"});return true;}
  if(req.method==="GET"&&url.pathname===root+"usage/"){
    send(res,200,{allowance:{effective_plan:"team",event_quota:250000,events_remaining:249000}});return true;
  }
  if(req.method==="GET"&&url.pathname===root+"delivery-metrics/"){
    send(res,200,{window:{days:1,start:"2026-12-28T10:00:00Z",end:"2026-12-29T10:00:00Z"},
      events:{total:1000,delivered:540,failed:460,pending:0,recovered_after_retry:0,terminal_success_rate:54},
      attempts:{total:1000,succeeded:540,mean_duration_ms:10},queue:{retrying:0,failed:999,pending:0,due_pending:0,scheduled_pending:0,
        delivering:0,active_leases:0,expired_leases:0,oldest_pending_age_seconds:null,oldest_due_wait_seconds:null,oldest_expired_lease_age_seconds:null}});return true;
  }
  if(req.method==="GET"&&url.pathname===root+"destinations/"){
    send(res,200,{results:[{id:destination,name:"Queue fixture receiver",url:"https://receiver.example.invalid/hook",is_active:true,transport:"http"}],
      count:1,next:null,previous:null});return true;
  }
  if(req.method==="GET"&&url.pathname===root+"recovery-settings/"){
    send(res,200,{included:true,available:true,default_enabled:true,window_hours:24,max_replays_per_event:1,
      trigger:"successful_delivery",eligible_failure:"receiver_http_5xx",destinations:[]});return true;
  }
  if(url.pathname===root+"events/bulk-replay/"){
    if(role==="viewer"){send(res,403,{});return true;}
    if(req.method==="GET"){send(res,200,caps);return true;}
    if(req.method==="POST"){
      let raw="";for await(const chunk of req)raw+=chunk;
      const body=JSON.parse(raw);
      const expected=Array.from({length:25},(_,i)=>eventId(i+26));
      if(Object.keys(body).length===2&&JSON.stringify(body.event_ids)===JSON.stringify(expected)&&
        !state.pending&&state.lastRequest===body.request_id&&state.completed>0){
        send(res,200,{queued:expected.length,results:expected.map((id,i)=>({source_id:id,id:eventId(i+1001+(state.completed-1)*25),status:200}))});return true;
      }
      if(Object.keys(body).length!==2||JSON.stringify(body.event_ids)!==JSON.stringify(expected)||
        typeof body.request_id!=="string"|| (state.pending && state.pending!==body.request_id)||
        (!state.pending&&state.accepted.size&&scenario!=="acceptedhold")){
        send(res,418,{detail:"Unexpected fixture bulk selection or duplicate new request"});return true;
      }
      const retry=!!state.pending;
      state.pending=body.request_id;
      state.lastRequest=body.request_id;
      const partial=scenario==="partial"&&!retry;
      const ids=partial?expected.slice(0,1):expected;
      ids.forEach(id=>state.accepted.add(id));
      const results=expected.map((id,i)=>ids.includes(id)?
        {source_id:id,id:eventId(i+1001+state.completed*25),status:retry&&i===0?200:201}:{source_id:id,status:503,code:"REPLAY_UNCONFIRMED"});
      if(!partial){state.pending=null;state.completed++;}
      send(res,200,{queued:ids.length,results});return true;
    }
  }
  if(scenario==="switch"&&req.method==="GET"&&url.pathname==="/control/v2/projects/"+second+"/events/"){
    if(url.searchParams.get("queue")!=="dead-letter"||url.searchParams.get("page")!=="1"){send(res,418,{});return true;}
    send(res,200,{queue:"dead-letter",count:1,next:null,previous:null,results:[event(888)]});return true;
  }
  if(req.method==="GET"&&url.pathname===root+"events/"){
    if(!url.searchParams.has("queue")){
      if(scenario==="history"){
        const page=Number(url.searchParams.get("page")??1),size=Number(url.searchParams.get("page_size")??25);
        if(![5,10,20,25,50,100].includes(size)||!Number.isSafeInteger(page)||page<1){send(res,400,{});return true;}
        const rows=Array.from({length:137},(_,i)=>({...historical,id:eventId(i+1)}));
        send(res,200,{count:rows.length,next:page*size<rows.length?"https://fixture.invalid/next":null,
          previous:page>1?"https://fixture.invalid/previous":null,results:rows.slice((page-1)*size,page*size)});
      }else send(res,200,{count:1000,next:null,previous:null,results:[historical]});
      return true;
    }
    if(url.searchParams.get("queue")!=="dead-letter"||url.searchParams.get("page_size")!=="25"||url.searchParams.size!==3){
      send(res,418,{detail:"Unexpected fixture queue contract"});return true;}
    const page=Number(url.searchParams.get("page"));state.queueReads++;
    if(scenario==="switch"&&page===2)await new Promise(resolve=>setTimeout(resolve,1200));
    if(scenario==="denied"&&state.queueReads>1){send(res,403,{});return true;}
    let items=Array.from({length:460},(_,i)=>event(i+1));
    // Accepted replays are not success. Only a later real queue observation
    // in this fixture removes ancestors after the hypothetical delivery.
    if(scenario!=="acceptedhold"&&state.accepted.size && !state.pending && ++state.afterReads>=2)
      items=items.filter(item=>!state.accepted.has(item.id));
    const results=items.slice((page-1)*25,page*25);
    if(scenario==="wrongrow")results[0]=historical;
    send(res,200,{...(scenario==="missing"?{}:{queue:"dead-letter"}),count:items.length,
      next:items.length>page*25?"https://fixture.invalid/next":null,previous:page>1?"https://fixture.invalid/previous":null,results});return true;
  }
  send(res,404,{});return true;
}
