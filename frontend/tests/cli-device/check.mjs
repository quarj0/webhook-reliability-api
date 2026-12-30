// Actual Next BFF against a synthetic loopback control service. Never contacts
// a live API or receives a real credential/device code.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {createCipheriv,createHash,randomBytes} from "node:crypto";
import {createServer} from "node:http";
import {once} from "node:events";
import {setTimeout as wait} from "node:timers/promises";
const token="whrctl_fixture_synthetic_only",secret=randomBytes(32).toString("hex");
const code="ABCD-EFGH",workspace="11111111-1111-4111-8111-111111111111",actor="22222222-2222-4222-8222-222222222222";
const calls=[];
let mode="ok";
const fixture=createServer(async(req,res)=>{
  assert.equal(req.headers.authorization,"Bearer "+token);
  const chunks=[];for await(const c of req)chunks.push(c);
  const raw=Buffer.concat(chunks).toString(),data=raw?JSON.parse(raw):null;
  calls.push({method:req.method,url:req.url,data});
  const send=(status,value)=>{res.writeHead(status,{"Content-Type":"application/json"});res.end(status===204?undefined:JSON.stringify(value));};
  if(mode==="mfa")return send(403,{detail:"Complete MFA before managing tokens.",private:"MUST_NOT_RELAY"});
  if(mode==="expired")return send(410,{detail:"Fixture code expired"});
  if(mode==="unavailable")return send(503,{token:"MUST_NOT_RELAY"});
  if(req.url==="/control/v2/auth/cli/device/inspect/"&&req.method==="POST"){
    assert.deepEqual(data,{user_code:code});
    return send(200,{user_code:mode==="wrong_code"?"ZZZZ-ZZZZ":code,expires_at:new Date(Date.now()+550000).toISOString(),actor:{id:actor,email:"fixture@example.invalid",raw_token:"MUST_NOT_RELAY"},workspaces:[{id:workspace,name:"Fixture Workspace",role:"developer",device_code:"MUST_NOT_RELAY"}],permission:"workspace_project_management",token:"MUST_NOT_RELAY"});
  }
  if(req.url==="/control/v2/auth/cli/device/decide/"&&req.method==="POST"){
    assert.ok(data.decision==="approve"&&data.workspace_id===workspace||data.decision==="deny"&&!Object.hasOwn(data,"workspace_id"));
    assert.equal(data.user_code,code);
    return send(mode==="bad_receipt"?200:204,{token:"MUST_NOT_RELAY"});
  }
  if(req.url==="/control/v2/security/management-tokens/?page=1&page_size=50"&&req.method==="GET"){
    return send(200,{tokens:[{id:workspace,name:"Automation",masked_token:mode==="raw_mask"?"whrctl_RAW_SECRET_VALUE":"whrctl_0123456789abcdef_...abcd",status:"active",created_at:"2026-12-22T12:00:00Z",last_used_at:null,expires_at:"2027-01-22T12:00:00Z",revoked_at:null,token:"MUST_NOT_RELAY"}],has_more:false,next_page:null,token:"MUST_NOT_RELAY"});
  }
  return send(404,{});
});
fixture.listen(0,"127.0.0.1");const reserve=createServer().listen(0,"127.0.0.1");
await Promise.all([once(fixture,"listening"),once(reserve,"listening")]);
const port=reserve.address().port;reserve.close();const origin="http://127.0.0.1:"+port;
function cookie(raw=token){
  const iv=randomBytes(12),cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const value=Buffer.concat([cipher.update(JSON.stringify({version:1,token:raw,expiresAt:Date.now()+600000})),cipher.final()]);
  return "hookstride_web_session="+Buffer.concat([iv,cipher.getAuthTag(),value]).toString("base64url");
}
const next=spawn(process.execPath,["node_modules/next/dist/bin/next","dev","--webpack","--hostname","127.0.0.1","--port",String(port)],{env:{...process.env,NEXT_TELEMETRY_DISABLED:"1",HOOKSTRIDE_SESSION_SECRET:secret,HOOKSTRIDE_BACKEND_ORIGIN:"http://127.0.0.1:"+fixture.address().port},stdio:"inherit"});
const headers={Origin:origin,Cookie:cookie(),"Content-Type":"application/json"};
const post=(operation,data,h=headers)=>fetch(origin+"/api/cli/device/"+operation,{method:"POST",headers:h,body:JSON.stringify(data)});
try{
  for(let i=0;;i++){if(i===120||next.exitCode!==null)throw Error("Next fixture unavailable");if(await fetch(origin+"/login").then(r=>r.ok,()=>false))break;await wait(250);}
  assert.equal((await post("inspect",{user_code:code},{Origin:origin,"Content-Type":"application/json"})).status,401);
  assert.equal((await post("inspect",{user_code:code},{...headers,Origin:"https://attacker.invalid"})).status,403);
  assert.equal((await post("inspect",{user_code:code},{...headers,Cookie:cookie("whrsam_fixture_synthetic")})).status,403);
  assert.equal((await post("inspect",{user_code:code,device_code:"must-not-send"})).status,400);
  assert.equal((await post("inspect",{user_code:"1111-0000"})).status,400);
  assert.equal((await post("decide",{user_code:code,decision:"approve"})).status,400);
  assert.equal((await post("decide",{user_code:code,decision:"deny",workspace_id:workspace})).status,400);
  assert.equal((await post("decide",{user_code:code,decision:"approve",workspace_id:workspace,actor})).status,400);
  assert.equal((await post("inspect",{user_code:"X".repeat(3000)})).status,400);
  assert.equal(calls.length,0);
  assert.equal((await fetch(origin+"/api/cli/device/inspect",{headers})).status,405);
  let response=await post("inspect",{user_code:code});
  assert.equal(response.status,200);assert.equal(response.headers.get("cache-control"),"private, no-store");
  const inspected=await response.json();
  assert.deepEqual(inspected.actor,{id:actor,email:"fixture@example.invalid"});
  assert.deepEqual(inspected.workspaces,[{id:workspace,name:"Fixture Workspace",role:"developer"}]);
  assert(!JSON.stringify(inspected).includes("MUST_NOT_RELAY"));
  mode="wrong_code";assert.equal((await post("inspect",{user_code:code})).status,503);
  mode="mfa";response=await post("inspect",{user_code:code});assert.equal(response.status,403);assert(!JSON.stringify(await response.json()).includes("MUST_NOT_RELAY"));
  mode="expired";assert.equal((await post("inspect",{user_code:code})).status,400);
  mode="ok";assert.equal((await post("decide",{user_code:code,decision:"deny"})).status,204);
  response=await post("decide",{user_code:code,decision:"approve",workspace_id:workspace});assert.equal(response.status,204);assert.equal(await response.text(),"");
  mode="bad_receipt";response=await post("decide",{user_code:code,decision:"approve",workspace_id:workspace});assert.equal(response.status,503);assert(!JSON.stringify(await response.json()).includes("MUST_NOT_RELAY"));
  mode="unavailable";assert.equal((await post("decide",{user_code:code,decision:"deny"})).status,503);
  const management=origin+"/api/control/security/management-tokens?page=1";
  assert.equal((await fetch(management)).status,401);
  mode="mfa";assert.equal((await fetch(management,{headers})).status,403);
  mode="ok";response=await fetch(management,{headers});assert.equal(response.status,200);
  const rows=await response.json();assert.equal(rows.tokens[0].masked_token,"whrctl_0123456789abcdef_...abcd");assert(!JSON.stringify(rows).includes("MUST_NOT_RELAY"));
  mode="raw_mask";response=await fetch(management,{headers});assert.equal(response.status,503);assert(!JSON.stringify(await response.json()).includes("RAW_SECRET"));
  console.log("CLI device browser BFF: cookie/origin/shape, actor+workspace summary, strict empty decision receipt, no private code or raw token, masked management inventory/MFA denial.");
}finally{next.kill();fixture.close();}
