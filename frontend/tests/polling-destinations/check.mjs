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
const credentialId='55555555-5555-5555-5555-555555555555';
const token='whrctl_fixture_only_local_session_token';
const secret='whpc_'+'a'.repeat(64);
const prefix='whpc_aaaaaaaa...aaaa';
const root='/control/v2/projects/'+project+'/destinations/';
const polling=root+destination+'/polling/consumers/';
const timestamp='2026-01-01T00:00:00Z';
let hmacSecret='whsec_synthetic_first', hmacRevision=timestamp, hmacCalls=[], reauth=false, uncertain=false;
const eventId='66666666-6666-6666-6666-666666666666';
const historyRoot='/control/v2/projects/'+project+'/events/';
let badProgress=false, fakeAttempts=false;
const event={id:eventId,endpoint:destination,event_type:'fixture.event',destination_name:'Private ERP',created_at:timestamp,delivered_at:null,status:'pending',attempt_count:0,transport:'polling',polling:{position:'9007199254740993',consumer_groups:1,polled_groups:1,acknowledged_groups:1,state:'acknowledged'}};
let ready=false,role='developer',items=[],writes=[],badReceipt=false,leak=false;
const pull={id:destination,name:'Private ERP',transport:'polling',url:'',is_active:true,signing_protocol:null,auto_replay_enabled:false,auto_replay_available:false};
const cred={id:credentialId,prefix,allow_read:true,allow_ack:false,expires_at:timestamp};
const http={id:'77777777-7777-7777-7777-777777777777',name:'HTTP fixture',transport:'http',url:'https://receiver.invalid',is_active:true,signing_protocol:'hookstride_hmac'};
const unknown={id:'88888888-8888-8888-8888-888888888888',name:'Legacy fixture',url:'https://legacy.invalid',is_active:true};
const observationScopes=[],mtlsScopes=[];
const fixture=createServer(async(req,res)=>{
  assert.equal(req.headers.authorization,'Bearer '+token);
  const url=new URL(req.url,'http://127.0.0.1');
  const send=(status,data,headers={})=>{res.writeHead(status,{'Content-Type':'application/json',...headers});res.end(status===204?'':JSON.stringify(data));};
  if(url.pathname==='/control/v2/projects/') return url.searchParams.get('environment')==='production'
    ?send(200,[{id:project,account_id:account,name:'Fixture',slug:'fixture',role,environment:'production',is_active:true}],{'X-Hookstride-Project-Environment':'v1:production'})
    :send(400,{environment:['Invalid']});
  const historyEvent=badProgress==='extra'?{...event,polling:{...event.polling,token:secret}}:
    badProgress?{...event,polling:{...event.polling,state:'queued'}}:event;
  if(url.pathname===historyRoot)return send(200,{count:1,next:null,previous:null,results:[historyEvent]});
  if(url.pathname===historyRoot+eventId+'/')return send(200,{...historyEvent,attempts:fakeAttempts?[{attempt_number:1,created_at:timestamp}]:[],payload:{fixture:true}});
  if(url.pathname.endsWith('/dashboard-secret-challenge/')){
    let raw='';for await(const chunk of req)raw+=chunk;
    const body=JSON.parse(raw);hmacCalls.push({path:url.pathname,body});
    assert.deepEqual(body,{operation:'reveal',expected_updated_at:hmacRevision});
    return send(201,{challenge:'99999999-9999-9999-9999-999999999999',method:'email',expires_in:300});
  }
  if(url.pathname.endsWith('/dashboard-reveal-secret/') || url.pathname.endsWith('/dashboard-rotate-secret/')){
    if(req.method==='OPTIONS')return send(200,{},{Allow:'POST, OPTIONS'});
    let raw='';for await(const chunk of req)raw+=chunk;
    const body=JSON.parse(raw);hmacCalls.push({path:url.pathname,body});
    if(role==='viewer')return send(403,{});
    if(!url.pathname.startsWith(root+http.id+'/'))return send(404,{});
    if(reauth&&!body.challenge)return send(403,{code:'DESTINATION_REAUTH_REQUIRED',detail:'Verify',...(reauth==='email'?{method:'email'}:{})});
    if(url.pathname.endsWith('/dashboard-reveal-secret/')){
      if(reauth==='email')assert.deepEqual(body,{challenge:'99999999-9999-9999-9999-999999999999',code:'12345678'});
      else assert.deepEqual(body,{});
      return send(200,{endpoint:http.id,signing_secret:hmacSecret});
    }
    if(body.confirm!==true || body.expected_updated_at!==hmacRevision)return send(409,{});
    hmacSecret='whsec_synthetic_rotated';hmacRevision='2026-01-01T00:00:01Z';
    return uncertain?send(503,{}):send(200,{endpoint:http.id,updated_at:hmacRevision,projection_state:'pending'});
  }
  if(req.method==='OPTIONS')return send(200,{},{Allow:'GET, POST, PATCH, DELETE, OPTIONS'});
  if(url.pathname===root+'observability/') {observationScopes.push(url.searchParams.getAll('destination'));return send(404,{});}
  if(url.pathname.endsWith('/mtls/')) {
    mtlsScopes.push(url.pathname);
    return url.pathname===root+http.id+'/mtls/'?send(200,{entitled:true,state:'not_configured',activation_available:false,delivery_authentication_enforced:false,fingerprint:null,valid_until:null,updated_at:null}):send(404,{});
  }
  if(url.pathname===root&&req.method==='GET')return send(200,{results:items,count:items.length,next:null,previous:null},
    ready?{'X-Hookstride-Polling-Consumer-Group-Limit':'1'}:{});
  if(url.pathname===root&&req.method==='POST'){
    let raw='';for await(const chunk of req)raw+=chunk;
    writes.push(JSON.parse(raw));items=[pull];
    return send(201,badReceipt?{destination:pull,signing_secret:secret}:{destination:pull});
  }
  if(url.pathname===root+destination+'/'&&req.method==='GET')return send(200,pull);
  if(url.pathname===root+destination+'/'&&req.method==='PATCH'){
    let raw='';for await(const chunk of req)raw+=chunk;writes.push(JSON.parse(raw));
    return send(200,{...pull,...writes.at(-1)});
  }
  if(url.pathname===polling&&req.method==='GET')return send(200,{group_limit:1,group_count:1,retained_from:'1',next_position:'10',groups:[{id:consumer,name:'default',acknowledged_position:'0',delivered_position:'0',retained_backlog:'9',lag:'9',oldest_unacknowledged_age_seconds:15,retention_gap:false,created_at:timestamp,last_fetch_at:null,last_ack_at:null}],ignored_secret:secret});
  if(url.pathname===polling+consumer+'/credentials/'&&req.method==='GET')return send(200,{results:[{...cred,created_at:timestamp,revoked_at:null,...(leak?{token:secret}:{})}],next_cursor:null});
  if(url.pathname.startsWith(polling)&&req.method!=='GET'){
    if(role==='viewer')return send(403,{});
    let raw='';for await(const chunk of req)raw+=chunk;writes.push(JSON.parse(raw));
    if(url.pathname.endsWith('/revoke/')||req.method==='DELETE')return send(204,null);
    if(url.pathname===polling)return send(201,{id:consumer});
    return send(201,{...cred,token:secret,ignored_secret:'must not relay'});
  }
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
  const live=origin+'/api/dashboard/live',scope={project,destination},control=origin+'/api/dashboard/polling';
  const post=(url,body,h=headers)=>fetch(url,{headers:h,method:'POST',body:JSON.stringify(body)});
  const create=(extra={})=>post(live,{destination_action:'create',project_id:project,name:'Private ERP',transport:'polling',...extra});
  const inventory=()=>fetch(live+'?section=destinations&project='+project,{headers}).then(r=>r.json());
  assert.equal((await inventory()).capabilities.pollingCreate,false);
  assert.equal((await create()).status,409);
  assert.equal(writes.length,0);
  ready=true;
  assert.equal((await inventory()).capabilities.pollingCreate,true);
  for(const extra of [{url:'https://receiver.invalid'},{signing_protocol:'hookstride_hmac'},{project_id:account}])
    assert.ok([400,404].includes((await create(extra)).status));
  role='viewer';
  assert.equal((await create()).status,403);
  role='developer';
  assert.equal(writes.length,0);
  let response=await create();
  assert.equal(response.status,201);
  assert.deepEqual(writes.at(-1),{name:'Private ERP',transport:'polling'});
  assert.equal((await response.json()).destination.signing_protocol,null);
  // Mixed inventory: only explicit HTTP can probe mTLS; polling keeps separate
  // leased observability and an unknown legacy transport never impersonates HTTP.
  role='owner';items=[pull,unknown];
  let mixed=await inventory();assert.equal(mixed.capabilities.mtls,false);
  assert.equal(mixed.results[1].transport,null);assert.equal(mtlsScopes.length,0);
  items=[pull,unknown,http];
  mixed=await inventory();assert.equal(mixed.capabilities.mtls,true);assert.equal(mixed.capabilities.pollingCreate,true);
  assert.deepEqual(mtlsScopes,[root+http.id+'/mtls/']);
  assert.deepEqual(observationScopes.at(-1),[unknown.id,http.id]);
  assert.equal(mixed.results[0].signing_protocol,null);assert.equal(mixed.results[0].observation,null);
  role='developer';items=[pull];
  badReceipt=true;
  assert.equal((await create()).status,503);
  badReceipt=false;
  const edit=(extra)=>post(live,{destination_action:'edit',project_id:project,destination_id:destination,name:'Renamed',...extra});
  assert.equal((await edit({url:'https://receiver.invalid'})).status,400);
  assert.equal((await edit({})).status,200);
  assert.deepEqual(writes.at(-1),{name:'Renamed'});
  assert.equal((await post(live,{destination_action:'rotate',project_id:project,destination_id:destination})).status,400);
  const secretAction=(action,extra={},destinationId=http.id,h=headers)=>post(live,{
    destination_action:action,project_id:project,destination_id:destinationId,...extra
  },h);
  assert.equal((await secretAction('reveal',{},destination)).status,404);
  assert.equal((await secretAction('reveal',{extra:true})).status,400);
  assert.equal((await secretAction('reveal',{},http.id,{...headers,Origin:'https://foreign.invalid'})).status,403);
  role='viewer';assert.equal((await secretAction('reveal')).status,403);role='developer';
  reauth=true;let revealed=await secretAction('reveal');assert.equal(revealed.status,403);
  assert.equal((await revealed.json()).code,'DESTINATION_REAUTH_REQUIRED');reauth=false;
  revealed=await secretAction('reveal');assert.equal(revealed.status,200);
  assert.equal(revealed.headers.get('cache-control'),'private, no-store');
  assert.deepEqual(await revealed.json(),{id:http.id,signing_secret:hmacSecret});
  reauth='email';
  let step=await secretAction('reveal');
  assert.equal(step.status,403);assert.equal((await step.json()).method,'email');
  step=await secretAction('challenge',{operation:'reveal',expected_updated_at:hmacRevision});
  assert.equal(step.status,201);assert.equal(step.headers.get('cache-control'),'private, no-store');
  const challenge=(await step.json()).challenge;
  assert.equal((await secretAction('reveal',{challenge,code:'bad'})).status,400);
  step=await secretAction('reveal',{challenge,code:'12345678'});
  assert.equal(step.status,200);assert.equal((await step.json()).signing_secret,hmacSecret);
  reauth=false;
  const rotatePayload={confirm:true,expected_updated_at:timestamp};
  assert.equal((await secretAction('rotate',{...rotatePayload,confirm:false})).status,400);
  const rotation=await secretAction('rotate',rotatePayload);assert.equal(rotation.status,200);
  assert.deepEqual(await rotation.json(),{id:http.id,updated_at:hmacRevision,projection_state:'pending'});
  assert.equal((await secretAction('rotate',rotatePayload)).status,409);
  assert.equal((await secretAction('reveal').then(r=>r.json())).signing_secret,hmacSecret);
  uncertain=true;
  const previousCalls=hmacCalls.length;
  const ambiguous=await secretAction('rotate',{confirm:true,expected_updated_at:hmacRevision});
  assert.equal(ambiguous.status,503);assert.match((await ambiguous.json()).detail,/verify the current signing secret/i);
  assert.equal(hmacCalls.length,previousCalls+1);
  assert(hmacCalls.every(c=>c.path.includes('/dashboard-')));
  const query=control+'?'+new URLSearchParams(scope);
  response=await fetch(query,{headers});
  assert.equal(response.status,200);
  const groups=await response.json();
  assert.equal(groups.groups[0].retained_backlog,'9');
  assert.equal(groups.groups[0].lag,'9');assert.equal(groups.groups[0].oldest_unacknowledged_age_seconds,15);
  assert.equal(JSON.stringify(groups).includes(secret),false);
  const creds=query+'&consumer='+consumer;
  response=await fetch(creds,{headers});assert.equal(response.status,200);
  assert.equal(JSON.stringify(await response.json()).includes(secret),false);
  leak=true;assert.equal((await fetch(creds,{headers})).status,503);leak=false;
  const issue={...scope,action:'issue',consumer,allow_read:true,allow_ack:false,expires_days:90};
  assert.equal((await post(control,{...issue,destination:account})).status,404);
  assert.equal((await post(control,{...issue,allow_read:false})).status,400);
  assert.equal((await post(control,{...issue,allow_read:false,allow_ack:true})).status,400);
  assert.equal((await post(control,{...issue,expires_days:366})).status,400);
  assert.equal((await post(control,{...issue,token:secret})).status,400);
  assert.equal((await post(control,issue,{...headers,Origin:'https://evil.invalid'})).status,403);
  role='viewer';assert.equal((await post(control,issue)).status,403);role='developer';
  response=await post(control,issue);assert.equal(response.status,201);
  assert.deepEqual(writes.at(-1),{expires_days:90,allow_read:true,allow_ack:false});
  const issued=await response.json();assert.equal(issued.token,secret);assert.equal('ignored_secret' in issued,false);
  assert.equal((await post(control,{...scope,action:'rotate',consumer,credential:credentialId,expires_days:30})).status,201);
  assert.equal((await post(control,{...scope,action:'revoke',consumer,credential:credentialId})).status,204);
  assert.equal((await post(control,{...scope,action:'delete-group',consumer,confirmation_name:'default'})).status,204);
  assert.equal((await fetch(query)).status,401);
  // The authenticated dashboard inspector uses these exact BFF routes, not
  // /api/projects/.../events. Retain validated polling metadata on both.
  const logs=live+'?section=logs&project='+project;
  const detail=live+'?section=event-detail&project='+project+'&event='+eventId;
  response=await fetch(logs,{headers});assert.equal(response.status,200);
  let row=(await response.json()).results[0];assert.equal(row.transport,'polling');
  assert.deepEqual(row.polling,event.polling);
  response=await fetch(detail,{headers});assert.equal(response.status,200);
  const inspected=await response.json();assert.equal(inspected.event.transport,'polling');
  assert.deepEqual(inspected.event.polling,event.polling);assert.deepEqual(inspected.attempts,[]);
  assert.equal(inspected.payload_json,'{"fixture":true}');
  for(const invalid of [true,'extra']){
    badProgress=invalid;
    assert.equal((await fetch(logs,{headers})).status,503);
    assert.equal((await fetch(detail,{headers})).status,503);
  }
  badProgress=false;fakeAttempts=true;assert.equal((await fetch(detail,{headers})).status,503);fakeAttempts=false;
  assert.equal((await fetch(logs.replace(project,account),{headers})).status,404);
  const history=origin+'/api/projects/'+project+'/events/';
  response=await fetch(history,{headers});assert.equal(response.status,200);
  assert.equal((await response.json()).results[0].polling.position,'9007199254740993');
  badProgress=true;assert.equal((await fetch(history,{headers})).status,503);badProgress=false;
  response=await fetch(history+eventId,{headers});assert.equal(response.status,200);
  assert.equal((await response.json()).polling.state,'acknowledged');
  console.log('Polling BFF: actual scope, capability, URL exclusion, one-time secret, rotation/revoke and group deletion paths passed.');
}finally{server.kill('SIGTERM');fixture.close();await once(server,'exit').catch(()=>{});}
