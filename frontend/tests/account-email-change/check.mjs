// Actual Next BFF routes with a signed fixture session and isolated loopback backend.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {createCipheriv,createHash,randomBytes} from "node:crypto";
import {createServer} from "node:http";
import {once} from "node:events";
import {setTimeout as wait} from "node:timers/promises";
const token="whrctl_fixture_email_change";
const first="a".repeat(64), second="b".repeat(64);
const target="updated@example.invalid", endpoint="/control/v2/account/email-change/";
const receipt={pending_email:target,expires_at:new Date(Date.now()+600000).toISOString(),challenge:first};
let active=null, olderBackend=false, writes=[];
const fixture=createServer(async(req,res)=>{
  assert.equal(req.headers.authorization,"Bearer "+token);
  const send=(status,data)=>{res.writeHead(status,{"Content-Type":"application/json"});res.end(JSON.stringify(data));};
  let raw="";for await(const chunk of req)raw+=chunk;
  const body=raw?JSON.parse(raw):null;
  if(req.url===endpoint&&req.method==="OPTIONS"){
    res.writeHead(200,{"Allow":olderBackend?"POST, OPTIONS":"GET, POST, DELETE, OPTIONS","Content-Type":"application/json"});
    return res.end("{}");
  }
  if(req.url===endpoint&&req.method==="GET")return olderBackend?send(405,{}):send(200,{pending:active,secret:"not-for-browser"});
  if(req.url===endpoint&&req.method==="POST"){
    writes.push({method:"POST",body});
    if(olderBackend)return send(202,{pending_email:target,expires_at:receipt.expires_at});
    active={...receipt,secret:"not-for-browser"};
    return send(202,active);
  }
  if(req.url===endpoint&&req.method==="DELETE"){
    writes.push({method:"DELETE",body});
    if(active?.challenge===body.challenge)active=null;
    res.writeHead(204);return res.end();
  }
  if(req.url===endpoint+"confirm/"&&req.method==="POST"){
    writes.push({method:"CONFIRM",body});
    if(active?.challenge!==body.challenge)return send(400,{code:["No pending email change found."],secret:"not-for-browser"});
    active=null;return send(200,{email:target,secret:"not-for-browser"});
  }
  return send(404,{});
});
const reserve=createServer().listen(0,"127.0.0.1");
fixture.listen(0,"127.0.0.1");
await Promise.all([once(reserve,"listening"),once(fixture,"listening")]);
const port=reserve.address().port;reserve.close();
const origin="http://127.0.0.1:"+port, sessionKey=randomBytes(32).toString("hex"),iv=randomBytes(12);
const cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(sessionKey).digest(),iv);
const data=Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt:Date.now()+3600000})),cipher.final()]);
const headers={Origin:origin,Cookie:"hookstride_web_session="+Buffer.concat([iv,cipher.getAuthTag(),data]).toString("base64url"),"Content-Type":"application/json"};
const child=spawn(process.execPath,["node_modules/next/dist/bin/next","dev","--hostname","127.0.0.1","--port",String(port)],{
  env:{...process.env,NEXT_TELEMETRY_DISABLED:"1",HOOKSTRIDE_SESSION_SECRET:sessionKey,HOOKSTRIDE_BACKEND_ORIGIN:"http://127.0.0.1:"+fixture.address().port},stdio:"inherit",
});
try{
  for(let i=0;;i++){if(i===120||child.exitCode!==null)throw Error("Next fixture failed");if(await fetch(origin+"/login").then(r=>r.ok,()=>false))break;await wait(250);}
  const url=origin+"/api/account/email-change";
  const send=(method,body,path="",h=headers)=>fetch(url+path,{method,headers:h,...(body?{body:JSON.stringify(body)}:{})});
  assert.equal((await fetch(url)).status,401);
  assert.equal((await send("DELETE",{challenge:first},"",{...headers,Origin:"https://unrelated.invalid"})).status,403);
  assert.equal((await send("POST",{email:target},"",{...headers,Origin:"https://unrelated.invalid"})).status,403);
  assert.equal((await send("POST",{code:"123456"},"/confirm")).status,400);
  assert.equal((await send("DELETE",{challenge:"bad"})).status,400);
  assert.equal((await send("POST",{email:target,user_id:2})).status,400);
  assert.equal(writes.length,0);
  let response=await send("GET");
  assert.deepEqual(await response.json(),{pending:null});
  assert.match(response.headers.get("cache-control"),/no-store/);
  olderBackend=true;
  assert.equal((await send("GET")).status,405);
  assert.equal((await send("POST",{email:target})).status,502);
  assert.equal((await send("POST",{code:"123456",challenge:first},"/confirm")).status,502);
  assert.equal((await send("DELETE",{challenge:first})).status,502);
  assert.equal(writes.length,0);
  olderBackend=false;
  response=await send("POST",{email:target});
  assert.equal(response.status,202);
  assert.deepEqual(await response.json(),receipt);
  response=await send("GET");
  assert.deepEqual(await response.json(),{pending:receipt});
  assert.equal((await send("DELETE",{challenge:second})).status,204);
  assert.deepEqual(await (await send("GET")).json(),{pending:receipt});
  response=await send("POST",{code:"123456",challenge:second},"/confirm");
  assert.equal(response.status,400);
  assert.deepEqual(await response.json(),{detail:"No pending email change found."});
  response=await send("POST",{code:"123456",challenge:first},"/confirm");
  assert.deepEqual(await response.json(),{email:target});
  assert.deepEqual(await (await send("GET")).json(),{pending:null});
  await send("POST",{email:target});
  assert.equal((await send("DELETE",{challenge:first})).status,204);
  assert.deepEqual(await (await send("GET")).json(),{pending:null});
  assert.deepEqual(writes.filter(x=>x.method==="CONFIRM").map(x=>x.body),[{code:"123456",challenge:second},{code:"123456",challenge:first}]);
  console.log("Email change BFF: exact origin/session/generation, cancellation, fail-closed older backend, no receipt secret leakage.");
}finally{child.kill();fixture.close();}
