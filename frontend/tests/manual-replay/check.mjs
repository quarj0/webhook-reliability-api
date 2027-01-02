// Actual Next BFF routes, signed fixture session and isolated loopback API.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {createCipheriv,createHash,randomBytes} from "node:crypto";
import {createServer} from "node:http";
import {once} from "node:events";
import {setTimeout as wait} from "node:timers/promises";
const project="11111111-1111-1111-1111-111111111111", workspace="22222222-2222-2222-2222-222222222222";
const first="33333333-3333-3333-3333-333333333333", second="44444444-4444-4444-4444-444444444444";
const requestID="55555555-5555-5555-5555-555555555555", accepted="66666666-6666-6666-6666-666666666666";
const pollingEvent="77777777-7777-7777-7777-777777777777";
const token="whrctl_fixture_test_only_replay";
const prefix="/control/v2/projects/"+project+"/events/";
let django=false;
let role="developer", eligible=true, manual=true, malformed=false, writes=[];
const fixture=createServer(async(req,res)=>{
  assert.equal(req.headers.authorization,"Bearer "+token);
  const url=new URL(req.url,"http://127.0.0.1");
  const send=(status,data,headers={})=>{res.writeHead(status,{"Content-Type":"application/json",...headers});res.end(JSON.stringify(data));};
  if(url.pathname==="/control/v2/projects/")return url.searchParams.get("environment")==="production"?
    send(200,[{id:project,account_id:workspace,name:"Fixture",slug:"fixture",role,environment:"production",is_active:true}],{'X-Hookstride-Project-Environment':'v1:production'}):send(400,{environment:["Invalid"]});
  if(url.pathname===prefix+"bulk-replay/"&&req.method==="GET"){
    if(django)return send(200,{runtime:"django",receipt_protocol:"django-v1",manual_available:true,available:false,included:false,max_batch:100});
    return send(200,{runtime:"go",manual_available:manual,available:eligible,included:eligible,max_batch:25,secret:"not-for-browser"});
  }
  if(req.method==="POST"&&url.pathname===prefix+pollingEvent+"/replay/")return send(409,{code:"EVENT_NOT_REPLAYABLE",private_detail:"not-for-browser"});
  if(req.method==="POST"&&(url.pathname===prefix+"dashboard-replay/"||url.pathname===prefix+first+"/replay/"||url.pathname===prefix+"bulk-replay/")){
    let raw="";for await(const chunk of req)raw+=chunk;
    writes.push({path:url.pathname,body:JSON.parse(raw)});
    const successful={source_id:malformed?second:first,id:accepted,status:201,secret:"not-for-browser"};
    if(url.pathname===prefix+"dashboard-replay/")return send(200,{queued:1,results:[successful]});
    if(url.pathname===prefix+first+"/replay/")return send(201,successful);
    return send(200,{queued:1,results:[successful,{source_id:second,status:503,code:"REPLAY_UNCONFIRMED",secret:"not-for-browser"}],secret:"not-for-browser"});
  }
  return send(404,{});
});
const reserve=createServer().listen(0,"127.0.0.1");
fixture.listen(0,"127.0.0.1");
await Promise.all([once(reserve,"listening"),once(fixture,"listening")]);
const port=reserve.address().port;reserve.close();
const origin="http://127.0.0.1:"+port;
const sessionKey=randomBytes(32).toString("hex"),iv=randomBytes(12);
const cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(sessionKey).digest(),iv);
const data=Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt:Date.now()+3600000})),cipher.final()]);
const headers={Origin:origin,Cookie:"hookstride_web_session="+Buffer.concat([iv,cipher.getAuthTag(),data]).toString("base64url"),"Content-Type":"application/json"};
const server=spawn(process.execPath,["node_modules/next/dist/bin/next","dev","--hostname","127.0.0.1","--port",String(port)],{
  env:{...process.env,NEXT_TELEMETRY_DISABLED:"1",HOOKSTRIDE_SESSION_SECRET:sessionKey,HOOKSTRIDE_BACKEND_ORIGIN:"http://127.0.0.1:"+fixture.address().port},stdio:"inherit",
});
try{
  for(let i=0;;i++){
    if(i===120||server.exitCode!==null)throw Error("Next fixture did not start");
    if(await fetch(origin+"/login").then(r=>r.ok,()=>false))break;
    await wait(250);
  }
  const root=origin+"/api/dashboard/live";
  const post=(extra={},customHeaders=headers)=>fetch(root,{method:"POST",headers:customHeaders,body:JSON.stringify({replay_action:"single",project_id:project,request_id:requestID,event_ids:[first],...extra})});
  const capability=()=>fetch(root+"?section=replay-capabilities&project="+project,{headers});
  const response=await capability();
  assert.equal(response.status,200);
  assert.deepEqual(await response.json(),{project,capabilities:{runtime:"go",manual_available:true,available:true,included:true,max_batch:25}});
  assert.equal((await post({project_id:workspace})).status,404);
  assert.equal((await post({event_ids:[first,first]})).status,400);
  assert.equal((await post({private_token:"not-browser-data"})).status,400);
  assert.equal((await post({}, {...headers,Origin:"https://unrelated.invalid"})).status,403);
  role="viewer";
  assert.equal((await capability()).status,403);
  assert.equal((await post()).status,403);
  role="developer";eligible=false;
  assert.equal((await post({replay_action:"bulk",event_ids:[first,second]})).status,403);
  assert.equal(writes.length,0);
  const polling=await post({event_ids:[pollingEvent]});
  assert.equal(polling.status,409);
  assert.ok(!(await polling.text()).includes("not-for-browser"));
  const single=await post();
  assert.equal(single.status,201);
  assert.deepEqual(await single.json(),{project,request_id:requestID,results:[{source_id:first,id:accepted,status:201}],queued:1});
  assert.deepEqual(writes[0],{path:prefix+first+"/replay/",body:{request_id:requestID}});
  eligible=true;
  const bulk=await post({replay_action:"bulk",event_ids:[second,first]});
  assert.equal(bulk.status,200);
  assert.deepEqual(await bulk.json(),{project,request_id:requestID,queued:1,results:[{source_id:first,id:accepted,status:201},{source_id:second,status:503,code:"REPLAY_UNCONFIRMED"}]});
  assert.deepEqual(writes[1],{path:prefix+"bulk-replay/",body:{request_id:requestID,event_ids:[first,second]}});
  malformed=true;
  assert.equal((await post()).status,503);
  manual=false;eligible=false;
  assert.equal((await post()).status,403);
  assert.equal(writes.length,3);
  django=true;malformed=false;
  const confirmed=await post();
  assert.equal(confirmed.status,200);
  assert.deepEqual((await confirmed.json()).results,[{source_id:first,id:accepted,status:201}]);
  assert.deepEqual(writes[3],{path:prefix+"dashboard-replay/",body:{mode:"single",request_id:requestID,event_ids:[first]}});
  assert.equal((await post({replay_action:"bulk",event_ids:[first,second]})).status,403);
  console.log("Manual replay BFF: exact role, project, eligibility, request UUID, per-item receipts, no secret exposure.");
}finally{
  server.kill("SIGTERM");
  fixture.close();
}
