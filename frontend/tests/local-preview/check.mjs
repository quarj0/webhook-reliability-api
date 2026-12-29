// Real signed Next dashboard BFF, synthetic local-only upstream.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {createCipheriv,createHash,randomBytes} from "node:crypto";
import {createServer} from "node:http";
import {once} from "node:events";
import {setTimeout as wait} from "node:timers/promises";
import {fileURLToPath} from "node:url";
import {verifyLocalPreview} from "../../src/lib/local-preview.ts";
const project="11111111-1111-1111-1111-111111111111", workspace="22222222-2222-2222-2222-222222222222";
const token="whrctl_fixture_local_forwarding_only";
let role="developer", receipt="v1:production", scenario="slow", inventoryFailure=0, inventoryReads=0, sessionReads=0;
const fixture=createServer(async(req,res)=>{
  assert.equal(req.headers.authorization,"Bearer "+token);
  assert.equal(req.method,"GET");
  const send=(status,data,headers={})=>{res.writeHead(status,{"Content-Type":"application/json",...headers});res.end(JSON.stringify(data));};
  if(req.url==="/control/v2/projects/?environment=production"){
    inventoryReads++;
    if(inventoryFailure){inventoryFailure--;return send(503,{});}
    return send(200,[{id:project,account_id:workspace,name:"Fixture",slug:"fixture",role,environment:"production",is_active:true}],{"X-Hookstride-Project-Environment":receipt});
  }
  assert.equal(req.url,"/control/v2/projects/"+project+"/local-sessions/");
  sessionReads++;
  if(scenario==="slow") await wait(2000);
  if(scenario==="timeout"&&sessionReads===1){await wait(5500);if(res.destroyed)return;}
  if(scenario==="transient"&&sessionReads===1)return send(503,{private:"not-for-browser"});
  if(scenario==="rate"&&sessionReads===1)return send(429,{private:"not-for-browser"},{"Retry-After":"1"});
  if(scenario==="invalid-rate")return send(429,{private:"not-for-browser"},{"Retry-After":"1.5"});
  if(scenario==="invalid")return send(200,{sessions:[null],private:"not-for-browser"});
  if(scenario==="denied")return send(403,{private:"not-for-browser"});
  if(scenario==="expired")return send(401,{private:"not-for-browser"});
  return send(200,{sessions:[],private:"not-for-browser"});
});
const reserve=createServer().listen(0,"127.0.0.1");
fixture.listen(0,"127.0.0.1");
await Promise.all([once(reserve,"listening"),once(fixture,"listening")]);
const port=reserve.address().port;reserve.close();
const origin="http://127.0.0.1:"+port;
const sessionKey=randomBytes(32).toString("hex"),iv=randomBytes(12);
const cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(sessionKey).digest(),iv);
const data=Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt:Date.now()+3600000})),cipher.final()]);
const headers={Cookie:"hookstride_web_session="+Buffer.concat([iv,cipher.getAuthTag(),data]).toString("base64url")};
const preload=fileURLToPath(new URL("./fixture-fetch.mjs",import.meta.url));
const server=spawn(process.execPath,["node_modules/next/dist/bin/next","start","--hostname","127.0.0.1","--port",String(port)],{
  env:{...process.env,NEXT_TELEMETRY_DISABLED:"1",HOOKSTRIDE_SESSION_SECRET:sessionKey,
    HOOKSTRIDE_BACKEND_ORIGIN:"https://api-dev.hookstride.com",HOOKSTRIDE_PUBLIC_API_ORIGIN:"https://api-dev.hookstride.com",
    HOOKSTRIDE_LOCAL_PREVIEW_FIXTURE_ORIGIN:"http://127.0.0.1:"+fixture.address().port,
    NODE_OPTIONS:(process.env.NODE_OPTIONS||"")+" --import="+preload},stdio:"inherit",
});
try{
  for(let i=0;;i++){
    if(i===120||server.exitCode!==null)throw Error("Next fixture did not start");
    if(await fetch(origin+"/login").then(r=>r.ok,()=>false))break;
    await wait(250);
  }
  const get=(id=project,opts={})=>fetch(origin+"/api/dashboard/live?section=local-preview&project="+id,{headers,...opts});
  const verify=()=>verifyLocalPreview(signal=>get(project,{signal}),new AbortController().signal);
  let response=await get();
  assert.equal(response.status,200);
  assert.deepEqual(await response.json(),{available:true});
  assert.equal(response.headers.get("cache-control"),"private, no-store");
  assert.equal(sessionReads,1);
  scenario="transient";sessionReads=0;inventoryReads=0;
  assert.equal((await verify()).available,true);
  assert.equal(sessionReads,2);assert.equal(inventoryReads,2);
  scenario="timeout";sessionReads=0;inventoryReads=0;
  const timed=Date.now();
  assert.equal((await verify()).available,true);
  assert.equal(sessionReads,2);assert.equal(inventoryReads,2);assert.ok(Date.now()-timed>=4900);
  scenario="rate";sessionReads=0;inventoryReads=0;
  const started=Date.now();
  assert.equal((await verify()).available,true);
  assert.equal(sessionReads,2);assert.equal(inventoryReads,2);assert.ok(Date.now()-started>=950);
  scenario="invalid-rate";sessionReads=0;
  response=await get();assert.equal(response.status,429);
  assert.equal(response.headers.get("Retry-After"),null);
  assert.equal((await verify()).available,false);
  assert.equal(sessionReads,2); // one direct receipt, one verifier attempt; no automatic retry
  scenario="ready";sessionReads=0;inventoryReads=0;inventoryFailure=1;
  assert.equal((await verify()).available,true);
  assert.equal(sessionReads,1);assert.equal(inventoryReads,2);
  for(const [state,status,reason] of [["invalid",502,"invalid"],["denied",403,"restricted"],["expired",401,"session"]]){
    scenario=state;sessionReads=0;
    response=await get();assert.equal(response.status,status);
    assert.deepEqual(await response.json(),{available:false,reason});
    assert.equal(sessionReads,1);
  }
  sessionReads=0;
  role="viewer";assert.equal((await get()).status,403);
  role="developer";assert.equal((await get(workspace)).status,404);
  receipt="v1:testing";assert.equal((await get()).status,409);
  assert.equal((await get(project,{headers:{}})).status,401);
  assert.equal(sessionReads,0);
  console.log("Local forwarding real BFF: slow response, transient/rate-limit recovery, no session data, fresh inventory and denied scope.");
}finally{
  server.kill("SIGTERM");
  fixture.close();
}
