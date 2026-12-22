// Real Next routing adapter with a disposable loopback-only backend.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { setTimeout as wait } from 'node:timers/promises';

const project='11111111-1111-1111-1111-111111111111';
const account='22222222-2222-2222-2222-222222222222';
const endpoint='33333333-3333-3333-3333-333333333333';
const source='44444444-4444-4444-4444-444444444444';
const route='55555555-5555-5555-5555-555555555555';
const token='whrctl_fixture_test_only_session_token';
const root='/control/v2/projects/'+project+'/';
const destination={id:endpoint,name:'Receiver',is_active:true};
const sourceRow={id:source,name:'Fixture source',provider:'custom',routing:'rules',is_active:true,advanced_conditions:true,runtime:'go'};
let role='developer',version=1,current=null,ack=false,wrongScope=false,environment='production',sourceActive=true,sourceDeleted=false,advancedConditions=true;
const writes=[];
const revision=()=>`2026-12-21T02:00:0${version}.123456+00:00`;
const publication=()=>({id:source,is_active:sourceActive,revision:revision(),state:ack?(sourceActive?'active':'paused'):'pending',acknowledged:ack});
const fixture=createServer(async(req,res)=>{
  assert.equal(req.headers.authorization,'Bearer '+token);
  const url=new URL(req.url,'http://127.0.0.1');
  const send=(status,data,headers={})=>{res.writeHead(status,{'Content-Type':'application/json',...headers});res.end(JSON.stringify(data));};
  if(url.pathname==='/control/v2/projects/')return url.searchParams.get('environment')==='production'?
    send(200,[{id:project,account_id:account,environment,is_active:true,role}]):send(400,{environment:['Invalid']});
  if(req.method==='OPTIONS')return send(200,{}, {Allow:'GET, POST, PATCH, DELETE, OPTIONS'});
  if(url.pathname===root+'incoming/sources/')return send(200,{sources:sourceDeleted?[]:[{...sourceRow,is_active:sourceActive,advanced_conditions:advancedConditions}]});
  if(url.pathname===root+'destinations/')return send(200,{results:[destination],next:null,previous:null});
  if(url.pathname===root+'destinations/'+endpoint+'/')return send(200,destination);
  if(url.pathname===root+'incoming/sources/'+source+'/lifecycle/'&&req.method==='GET')return send(200,publication());
  if(req.method==='GET'&&url.pathname===root+'incoming/route-lifecycle/')return send(200,{routes:current?[current]:[]});
  let raw='';for await(const c of req)raw+=c;
  const data=raw?JSON.parse(raw):{};writes.push({method:req.method,path:url.pathname,data});
  if(url.pathname===root+'incoming/sources/'+source+'/lifecycle/'&&req.method==='PATCH'){
    assert.equal(typeof data.is_active,'boolean');sourceActive=data.is_active;version++;ack=false;return send(202,publication());
  }
  if(url.pathname===root+'incoming/sources/'+source+'/lifecycle/'&&req.method==='DELETE'){
    assert.equal(sourceActive,false);assert.equal(ack,true);sourceDeleted=true;res.writeHead(204);res.end();return;
  }
  if(url.pathname===root+'incoming/sources/'+source+'/routing-preview/'){
    assert.match(raw,/"amount":9007199254740993/);
    return send(200,{source:wrongScope?project:source,basis:'published',preview_only:true,destinations:[destination]});
  }
  if(url.pathname===root+'incoming/route-lifecycle/'&&req.method==='POST'){
    assert.equal(data.source,source);assert.equal(data.endpoint,endpoint);assert.equal(data.event_pattern,'order.*');
    current={id:route,source,endpoint,event_pattern:data.event_pattern,conditions:data.conditions,is_active:true,match_path:'',match_value:'',source_revision:revision()};
    return send(201,{id:route,source,deleted:false,route:current,publication:publication()});
  }
  if(url.pathname===root+'incoming/route-lifecycle/'+route+'/'){
    assert.equal(data.expected_revision,revision());version++;
    if(req.method==='DELETE'){current=null;return send(202,{id:route,source,deleted:true,route:null,publication:publication()});}
    assert.equal(req.method,'PATCH');
    current={...current,event_pattern:data.event_pattern,conditions:data.conditions,is_active:data.is_active,source_revision:revision()};
    return send(202,{id:route,source,deleted:false,route:current,publication:publication()});
  }
  return send(404,{});
});
const reserve=createServer().listen(0,'127.0.0.1');
fixture.listen(0,'127.0.0.1');await Promise.all([once(reserve,'listening'),once(fixture,'listening')]);
const port=reserve.address().port;reserve.close();const origin='http://127.0.0.1:'+port;
const sessionKey=randomBytes(32).toString('hex'),iv=randomBytes(12);
const cipher=createCipheriv('aes-256-gcm',createHash('sha256').update(sessionKey).digest(),iv);
const session=Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt:Date.now()+3600000})),cipher.final()]);
const headers={Origin:origin,Cookie:'hookstride_web_session='+Buffer.concat([iv,cipher.getAuthTag(),session]).toString('base64url'),'Content-Type':'application/json'};
const server=spawn(process.execPath,['node_modules/next/dist/bin/next','dev','--hostname','127.0.0.1','--port',String(port)],
  {env:{...process.env,NEXT_TELEMETRY_DISABLED:'1',HOOKSTRIDE_SESSION_SECRET:sessionKey,HOOKSTRIDE_BACKEND_ORIGIN:'http://127.0.0.1:'+fixture.address().port},stdio:'inherit'});
try{
  for(let i=0;;i++){if(i===120||server.exitCode!==null)throw Error('Next fixture did not start');
    if(await fetch(origin+'/login').then(r=>r.ok,()=>false))break;await wait(250);}
  const url=origin+'/api/dashboard/routing';
  const cond={mode:'any',rules:[{path:'data.paid',op:'eq',value:true}]};
  const create={action:'create',project_id:project,source_id:source,destination_id:endpoint,event_pattern:'order.*',conditions:cond};
  const post=(body,h=headers)=>fetch(url,{method:'POST',headers:h,body:JSON.stringify(body)});
  assert.equal((await fetch(url+'?project='+project)).status,401);
  assert.equal((await fetch(url+'?project='+account,{headers})).status,404);
  environment='testing';assert.equal((await fetch(url+'?project='+project,{headers})).status,503);environment='production';
  role='viewer';assert.equal((await post(create)).status,403);role='developer';
  assert.equal((await post(create,{...headers,Origin:'https://outside.example'})).status,403);
  assert.equal((await post({...create,source_id:account})).status,404);
  assert.equal(writes.length,0);
  const list=await fetch(url+'?project='+project,{headers});assert.equal(list.status,200);
  assert.equal((await list.json()).capabilities.create,true);
  let res=await post(create);assert.equal(res.status,201);let data=await res.json();
  assert.equal(data.publication.acknowledged,false);
  const status={action:'publication',project_id:project,source_id:source,revision:data.publication.revision};
  assert.equal((await (await post(status)).json()).acknowledged,false);
  ack=true;assert.equal((await (await post(status)).json()).acknowledged,true);ack=false;
  const edit={action:'edit',project_id:project,route_id:route,expected_revision:revision(),event_pattern:'invoice.*',conditions:{},is_active:true};
  res=await post(edit);assert.equal(res.status,202);data=await res.json();assert.equal(data.route.event_pattern,'invoice.*');
  assert.equal((await post(edit)).status,409);
  assert.equal((await (await post(status)).json()).superseded,true);
  const preview={action:'preview',project_id:project,source_id:source,event_type:'invoice.created',payload_json:'{"amount":9007199254740993}'};
  res=await post(preview);assert.equal(res.status,200);assert.equal((await res.json()).basis,'published');
  wrongScope=true;assert.equal((await post(preview)).status,503);wrongScope=false;
  // Free owners can preview event-pattern routing; advanced conditions
  // remain protected by the source's authoritative plan/runtime capability.
  role='owner';advancedConditions=false;
  res=await fetch(url+'?project='+project,{headers});assert.equal(res.status,200);
  const free=await res.json();
  assert.equal(free.capabilities.preview,true);
  assert.equal(free.sources[0].advanced_conditions,false);
  assert.equal((await post(create)).status,403);
  assert.equal((await post(preview)).status,200);
  role='viewer';
  res=await fetch(url+'?project='+project,{headers});assert.equal((await res.json()).capabilities.preview,false);
  assert.equal((await post(preview)).status,403);
  role='developer';advancedConditions=true;

  res=await post({action:'delete',project_id:project,route_id:route,expected_revision:revision()});
  assert.equal(res.status,202);assert.equal((await res.json()).route,null);
  const sourceOp={project_id:project,source_id:source};
  assert.equal((await post({...sourceOp,action:'source_delete'})).status,409);
  assert.equal((await post({...sourceOp,action:'source_toggle',source_id:account,is_active:false})).status,404);
  res=await post({...sourceOp,action:'source_toggle',is_active:false});assert.equal(res.status,202);assert.equal((await res.json()).acknowledged,false);
  assert.equal((await post({...sourceOp,action:'source_delete'})).status,409);
  ack=true;res=await post({...sourceOp,action:'source_state'});assert.equal(res.status,200);assert.equal((await res.json()).state,'paused');
  res=await post({...sourceOp,action:'source_toggle',is_active:true});assert.equal(res.status,202);
  res=await post({...sourceOp,action:'source_toggle',is_active:false});assert.equal(res.status,202);ack=true;
  res=await post({...sourceOp,action:'source_delete'});assert.equal(res.status,200);assert.equal((await res.json()).deleted,true);
  assert.equal((await post({...sourceOp,action:'source_state'})).status,404);
  assert.deepEqual(writes.map(w=>w.method),['POST','PATCH','POST','POST','POST','DELETE','PATCH','PATCH','PATCH','DELETE']);
  console.log('Routing adapter fixture passed: exact scope, revision, public/private, raw sample and mutations.');
}finally{
  server.kill('SIGTERM');fixture.close();await Promise.race([once(server,'exit'),wait(5000)]);
}
