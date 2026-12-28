// Actual Next BFF on loopback, synthetic backend fixture (no live credentials).
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createCipheriv,createHash,randomBytes} from 'node:crypto';
import {createServer} from 'node:http';
import {once} from 'node:events';
import {setTimeout as wait} from 'node:timers/promises';
const project='11111111-1111-1111-1111-111111111111';
const account='22222222-2222-2222-2222-222222222222';
const destination='33333333-3333-3333-3333-333333333333';
const consumer='44444444-4444-4444-4444-444444444444';
const token='whrctl_fixture_only_local_session_token';
const eventId='66666666-6666-6666-6666-666666666666';
const expires='2026-01-02T00:00:00Z';
const event={id:eventId,endpoint:destination,event_type:'fixture.event',destination_name:'Synthetic receiver',created_at:'2026-01-01T00:00:00Z',delivered_at:null,status:'pending',attempt_count:0,payload_preview:'bounded redacted sample',transport:'polling',polling:{position:'1',consumer_groups:0,polled_groups:0,acknowledged_groups:0,state:'no_consumers'}};
const historyRoot='/control/v2/projects/'+project+'/events/';
let creditStatus=null, fakeAttempts=false;
const fixture=createServer((req,res)=>{
  assert.equal(req.method,'GET');
  assert.equal(req.headers.authorization,'Bearer '+token);
  const url=new URL(req.url,'http://127.0.0.1');
  const send=(status,data,headers={})=>{res.writeHead(status,{'Content-Type':'application/json',...headers});res.end(JSON.stringify(data));};
  if(url.pathname==='/control/v2/projects/') return url.searchParams.get('environment')==='production'
    ?send(200,[{id:project,account_id:account,name:'Fixture',slug:'fixture',role:'viewer',environment:'production',is_active:true}],{'X-Hookstride-Project-Environment':'v1:production'})
    :send(400,{environment:['Invalid']});
  const heldEvent={...event,status:creditStatus,polling:undefined,credit_hold_expires_at:expires,last_http_status:200,last_receiver_response_ms:47,
    payload:{private:'must-not-show-held-body'},extra_context:'must-not-show-extra-field'};
  if(url.pathname===historyRoot){
    const filter=url.searchParams.get('status');
    return send(200,{count:filter?1:2,next:null,previous:null,results:filter?[heldEvent]:[{...event,id:consumer},heldEvent]});
  }
  if(url.pathname===historyRoot+eventId+'/')return send(200,{...heldEvent,attempts:fakeAttempts?[{attempt_number:1}]:[],
    endpoint_url:'https://fixture.invalid/must-not-show-held-url',inbound:{private:'must-not-show-inbound'}});
  if(url.pathname===historyRoot+consumer+'/')return send(200,{...event,id:consumer,attempts:[],payload:{fixture:'funded-read-is-unchanged'}});
  return send(404,{});
});
const reserve=createServer().listen(0,'127.0.0.1');fixture.listen(0,'127.0.0.1');
await Promise.all([once(reserve,'listening'),once(fixture,'listening')]);
const port=reserve.address().port;reserve.close();
const origin='http://127.0.0.1:'+port, sessionKey=randomBytes(32).toString('hex'),iv=randomBytes(12);
const cipher=createCipheriv('aes-256-gcm',createHash('sha256').update(sessionKey).digest(),iv);
const session=Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt:Date.now()+3600000})),cipher.final()]);
const headers={Origin:origin,Cookie:'hookstride_web_session='+Buffer.concat([iv,cipher.getAuthTag(),session]).toString('base64url'),'Content-Type':'application/json'};
const server=spawn(process.execPath,['node_modules/next/dist/bin/next','dev','--webpack','--hostname','127.0.0.1','--port',String(port)],{
 env:{...process.env,NEXT_TELEMETRY_DISABLED:'1',HOOKSTRIDE_SESSION_SECRET:sessionKey,HOOKSTRIDE_BACKEND_ORIGIN:'http://127.0.0.1:'+fixture.address().port},stdio:'inherit'
});
try{
  for(let i=0;;i++){
    if(i===120||server.exitCode!==null)throw Error('Next fixture did not start');
    if(await fetch(origin+'/login').then(r=>r.ok,()=>false)) break;
    await wait(250);
  }
  const live=origin+'/api/dashboard/live';
  const logs=live+'?section=logs&project='+project;
  const detail=live+'?section=event-detail&project='+project+'&event='+eventId;
  const projectEvents=origin+'/api/projects/'+project+'/events';
  const projectDetail=projectEvents+'/'+eventId;
  assert.equal((await fetch(projectEvents)).status,401);
  assert.equal((await fetch(projectDetail)).status,401);
  assert.equal((await fetch(projectDetail.replace(project,account),{headers})).status,404);
  assert.equal((await fetch(logs)).status,401);
  assert.equal((await fetch(logs.replace(project,account),{headers})).status,404);
  for(const state of ['held_for_credits','expired_for_credits']){
    creditStatus=state;
    const filtered=await fetch(logs+'&status='+state,{headers});assert.equal(filtered.status,200);
    assert.equal((await filtered.json()).results.length,1);
    const mixed=await fetch(logs,{headers});assert.equal(mixed.status,200);
    const rows=(await mixed.json()).results;assert.equal(rows.length,2);
    assert.equal(rows[1].status,state);assert.equal(rows[1].credit_hold_expires_at,expires);
    assert.equal(rows[0].payload_preview,'bounded redacted sample');
    assert.equal(rows[1].polling,undefined);
    assert.equal(rows[1].payload_preview,undefined);
    assert.equal(rows[1].last_http_status,undefined);
    assert.equal(rows[1].last_receiver_response_ms,undefined);
    const current=await fetch(detail,{headers});assert.equal(current.status,200);
    const receipt=await current.json();assert.deepEqual(receipt.attempts,[]);
    assert.equal(receipt.payload_json,null);
    const alternateList=await fetch(projectEvents+'?status='+state,{headers});assert.equal(alternateList.status,200);
    const listexact=await alternateList.json();assert.equal(listexact.results.length,1);
    assert.equal(listexact.results[0].status,state);assert.equal(listexact.results[0].credit_hold_expires_at,expires);
    assert.equal(listexact.results[0].payload,undefined);assert.equal(listexact.results[0].payload_preview,undefined);
    assert.doesNotMatch(JSON.stringify(listexact),/must-not-show/);
    const alternateDetail=await fetch(projectDetail,{headers});assert.equal(alternateDetail.status,200);
    const alternateReceipt=await alternateDetail.json();assert.equal(alternateReceipt.id,eventId);
    assert.equal(alternateReceipt.status,state);assert.equal(alternateReceipt.credit_hold_expires_at,expires);
    assert.deepEqual(alternateReceipt.attempts,[]);assert.equal(alternateReceipt.payload,null);
    assert.doesNotMatch(JSON.stringify(alternateReceipt),/must-not-show|bounded redacted sample/);
    fakeAttempts=true;
    assert.equal((await fetch(detail,{headers})).status,503);
    assert.equal((await fetch(projectDetail,{headers})).status,503);
    fakeAttempts=false;
  }
  const funded=await fetch(projectEvents+'/'+consumer,{headers});
  assert.equal(funded.status,200);assert.deepEqual((await funded.json()).payload,{fixture:'funded-read-is-unchanged'});
  creditStatus='arbitrary_unknown_status';assert.equal((await fetch(logs,{headers})).status,503);
  assert.equal((await fetch(logs+'&status=unknown',{headers})).status,400);
  console.log('Credit continuity signed-in BFF fixture passed.');
}finally{server.kill('SIGTERM');fixture.close();await once(server,'exit').catch(()=>{});}
