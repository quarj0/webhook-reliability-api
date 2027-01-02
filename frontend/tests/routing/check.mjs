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
const destination={id:endpoint,name:'Receiver',url:'https://receiver.example.test/hook',is_active:true};
const sourceRow={id:source,name:'Fixture source',provider:'custom',routing:'rules',is_active:true,advanced_conditions:true,runtime:'go'};
let role='developer',version=1,current=null,ack=false,wrongScope=false,environment='production',sourceActive=true,sourceDeleted=false,largeInventory=false,limited=false,inventoryScope='valid',modernPolicy=false;
let sourceScope='valid';
const receipt=scope=>scope==='missing'?{}:{project_id:scope==='wrong'?account:project};
const writes=[];
const revision=()=>`2026-12-21T02:00:0${version}.123456+00:00`;
const publication=()=>({id:source,is_active:sourceActive,revision:revision(),state:ack?(sourceActive?'active':'paused'):'pending',acknowledged:ack});
const fixture=createServer(async(req,res)=>{
  assert.equal(req.headers.authorization,'Bearer '+token);
  const url=new URL(req.url,'http://127.0.0.1');
  const send=(status,data,headers={})=>{res.writeHead(status,{'Content-Type':'application/json',...headers});res.end(JSON.stringify(data));};
  if(url.pathname==='/control/v2/projects/')return url.searchParams.get('environment')==='production'?
    send(200,[{id:project,account_id:account,name:'Fixture',slug:'fixture',environment,is_active:true,role}],{'X-Hookstride-Project-Environment':'v1:production'}):send(400,{environment:['Invalid']});
  if(req.method==='OPTIONS')return send(200,{}, {Allow:'GET, POST, PATCH, DELETE, OPTIONS'});
  if(url.pathname===root+'incoming/sources/'){
    const limit=Number(url.searchParams.get('limit')),offset=Number(url.searchParams.get('offset')??0);
    assert.ok(limit>=1&&limit<=100,'source lookup must remain bounded');
    const selected=url.searchParams.get('source_id');
    const primary={...sourceRow,is_active:sourceActive,has_source_default:current?.is_source_default===true};
    const all=sourceDeleted?[]:largeInventory?[
      ...Array.from({length:1024},(_,i)=>({...sourceRow,id:'60000000-0000-0000-0000-'+String(i+1).padStart(12,'0'),name:'Source '+i,has_source_default:false})),
      primary,
    ]:[primary];
    const matched=selected?all.filter(row=>row.id===selected):all;
    return send(200,{...receipt(sourceScope),sources:matched.slice(offset,offset+limit),count:matched.length,limit,offset,
      ...(modernPolicy?{connection_count_policy:{unlimited:true,commercial_limit:null,default_forwarding:false}}:limited?{connection_count_policy:{unlimited:false,commercial_limit:2,default_forwarding:false}}:largeInventory?{connection_count_policy:{unlimited:true,commercial_limit:null,default_forwarding:true}}:{})});
  }
  if(url.pathname===root+'incoming/routes/'&&req.method==='GET'){
    const limit=Number(url.searchParams.get('limit')),offset=Number(url.searchParams.get('offset')??0);
    return send(200,{...(inventoryScope==='missing'?{}:{project_id:inventoryScope==='wrong'?account:project}),
      routes:[],count:0,limit,offset});
  }
  if(url.pathname===root+'destinations/')return send(200,{results:[destination],next:null,previous:null});
  if(url.pathname===root+'destinations/'+endpoint+'/')return send(200,destination);
  if(url.pathname===root+'incoming/sources/'+source+'/lifecycle/'&&req.method==='GET')return send(200,publication());
  if(req.method==='GET'&&url.pathname===root+'incoming/route-lifecycle/'){
    const limit=Number(url.searchParams.get('limit')),offset=Number(url.searchParams.get('offset')??0);
    assert.ok(limit>=1&&limit<=100,'route lookup must remain bounded');
    const selected=url.searchParams.get('route_id');
    const matched=current&&(!selected||current.id===selected)?[current]:[];
    return send(200,{...receipt(inventoryScope),routes:matched.slice(offset,offset+limit),count:matched.length,limit,offset});
  }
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
    assert.equal(data.source,source);assert.equal(data.endpoint,endpoint);assert.equal(data.event_pattern,largeInventory?'*':'order.*');
    current={id:route,source,endpoint,event_pattern:data.event_pattern,conditions:data.conditions,is_active:true,match_path:'',match_value:'',source_revision:revision(),is_source_default:data.source_default===true};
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
  // A modern source inventory advertises connection_count_policy. Its matching
  // route page must carry the same project receipt, even when there are no rows.
  modernPolicy=true;
  const liveUrl=origin+'/api/dashboard/live?'+new URLSearchParams({
    section:'sources',project,sourcePage:'1',sourceLimit:'12',sourceSort:'volume',
  });
  let live=await fetch(liveUrl,{headers});assert.equal(live.status,200,await live.clone().text());
  assert.equal((await live.json()).sources[0].id,source);
  inventoryScope='wrong';assert.equal((await fetch(liveUrl,{headers})).status,503);
  inventoryScope='missing';assert.equal((await fetch(liveUrl,{headers})).status,503);
  const routingStatus=async()=> (await fetch(url+'?project='+project,{headers})).status;
  for(const scope of ['missing','wrong']){
    inventoryScope=scope;
    assert.equal(await routingStatus(),503);
    inventoryScope='valid';
    sourceScope=scope;
    assert.equal(await routingStatus(),503);
    assert.equal((await post(create)).status,503);
    sourceScope='valid';
  }
  assert.equal(await routingStatus(),200);
  modernPolicy=false;
  inventoryScope=sourceScope='missing';
  assert.equal(await routingStatus(),200);
  inventoryScope=sourceScope='valid';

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
  modernPolicy=true;
  const beforeEdit=writes.length;
  for(const scope of ['missing','wrong']){
    inventoryScope=scope;
    assert.equal((await post(edit)).status,503);
  }
  assert.equal(writes.length,beforeEdit);
  inventoryScope='valid';modernPolicy=false;
  res=await post(edit);assert.equal(res.status,202);data=await res.json();assert.equal(data.route.event_pattern,'invoice.*');
  assert.equal((await post(edit)).status,409);
  assert.equal((await (await post(status)).json()).superseded,true);
  const preview={action:'preview',project_id:project,source_id:source,event_type:'invoice.created',payload_json:'{"amount":9007199254740993}'};
  res=await post(preview);assert.equal(res.status,200);assert.equal((await res.json()).basis,'published');
  wrongScope=true;assert.equal((await post(preview)).status,503);wrongScope=false;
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
  assert.deepEqual(writes.map(w=>w.method),['POST','PATCH','POST','POST','DELETE','PATCH','PATCH','PATCH','DELETE']);
  // The target source is the 1025th record, absent from the initial page.
  // Mutation must re-read only its exact UUID, not depend on a complete inventory.
  largeInventory=true;sourceDeleted=false;sourceActive=false;ack=true;version=1;current=null;
  const firstPage=await fetch(url+'?project='+project,{headers});assert.equal(firstPage.status,200);
  const first=await firstPage.json();assert.equal(first.sources.length,100);
  assert.equal(first.sources.some(row=>row.id===source),false);assert.equal(first.sourceHasNext,true);
  const lastPage=await fetch(url+'?project='+project+'&sourcePage=11&routePage=1',{headers});
  assert.equal(lastPage.status,200);const last=await lastPage.json();
  assert.equal(last.sources.length,25);assert.equal(last.sourceHasNext,false);
  assert.equal(last.sources.find(row=>row.id===source).is_active,false);
  const baseline={...create,event_pattern:'*',conditions:{},source_default:true};
  const before=writes.length;res=await post(baseline);assert.equal(res.status,201);
  data=await res.json();assert.equal(data.route.is_source_default,true);
  assert.equal(data.publication.state,'paused');
  assert.equal(sourceActive,false);
  assert.equal((await post(baseline)).status,400);assert.equal(writes.length,before+1);
  limited=true;
  const persisted=await fetch(url+'?project='+project+'&sourcePage=11',{headers});
  assert.equal(persisted.status,200);
  const limitedInventory=await persisted.json();
  assert.equal(limitedInventory.defaultForwarding,false);
  assert.equal(limitedInventory.routes[0].is_source_default,true);
  assert.equal((await post(baseline)).status,400);
  assert.equal(writes.length,before+1);
  console.log('Routing adapter fixture passed: exact scope, revision, public/private, raw sample, mutations and bounded 1025-source lookup.');
}finally{
  server.kill('SIGTERM');fixture.close();await Promise.race([once(server,'exit'),wait(5000)]);
}
