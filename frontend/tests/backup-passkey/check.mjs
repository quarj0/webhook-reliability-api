// Actual loopback Next BFF routing against isolated fake backend; no live credential.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createCipheriv,createHash,randomBytes } from "node:crypto";
import { createServer } from "node:http";
import { once } from "node:events";
import { setTimeout as wait } from "node:timers/promises";

const token="whrctl_fixture_backup_passkey", primary="q".repeat(43);
const id="11111111-1111-1111-1111-111111111111";
const key="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP";
const codes=Array.from({length:10},(_,i)=>i.toString(16).padStart(16,"0"));
const writes=[];
let enabled=true;
const account="/control/v2/security/authenticator/backup-passkeys/";
const recovery="/control/v2/auth/mfa/recovery/";
const fixture=createServer(async(req,res)=>{
  const send=(status,value)=>{res.writeHead(status,{"Content-Type":"application/json"});res.end(JSON.stringify(value));};
  let raw="";for await(const part of req)raw+=part;
  const body=raw?JSON.parse(raw):null;
  if(req.url.startsWith(account)){
    assert.equal(req.headers.authorization,"Bearer "+token);
    if(req.method==="GET")return send(enabled?200:403,{passkeys:[{id,created_at:"2026-12-21",last_used_at:null,credential_id:"never-return"}]});
    writes.push({path:req.url,body});
    if(req.url===account+"start/")return send(200,{proof_id:id,publicKey:{challenge:primary},token:"do-not-disclose"});
    if(req.url===account+"complete/")return send(201,{id,public_key:"do-not-disclose"});
    if(req.url===account+id+"/revoke/")return send(200,{revoked:true});
  }
  if(req.url.startsWith(recovery)){
    assert.equal(req.headers.authorization,undefined);
    assert.equal(body.challenge,primary);
    writes.push({path:req.url,body});
    if(req.url===recovery+"passkey/status/")return send(enabled?200:403,{available:enabled});
    if(req.url===recovery+"passkey/start/")return send(200,{proof_id:id,publicKey:{challenge:primary},token:"do-not-disclose"});
    if(req.url===recovery+"passkey/verify/")return send(200,{proof_id:id,secret:key,uri:"otpauth://totp/fixture?secret="+key,token:"do-not-disclose"});
    if(req.url===recovery+"reenroll/")return send(200,{sign_in_again:true,recovery_codes:codes,token:"do-not-disclose"});
  }
  return send(404,{});
});
const reserve=createServer().listen(0,"127.0.0.1");fixture.listen(0,"127.0.0.1");
await Promise.all([once(reserve,"listening"),once(fixture,"listening")]);
const port=reserve.address().port;reserve.close();
const origin="http://127.0.0.1:"+port;
const sessionKey=randomBytes(32).toString("hex");
function seal(data){
  const iv=randomBytes(12),cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(sessionKey).digest(),iv);
  const ciphertext=Buffer.concat([cipher.update(JSON.stringify(data)),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),ciphertext]).toString("base64url");
}
const session="hookstride_web_session="+seal({version:1,token,expiresAt:Date.now()+60000});
const proof="hookstride_mfa_pending="+seal({challenge:primary,enrollmentRequired:false,expiresAt:Date.now()+60000});
const wrongProof="hookstride_mfa_pending="+seal({challenge:primary,enrollmentRequired:true,expiresAt:Date.now()+60000});
const child=spawn(process.execPath,["node_modules/next/dist/bin/next","dev","--hostname","127.0.0.1","--port",String(port)],{
  env:{...process.env,NEXT_TELEMETRY_DISABLED:"1",HOOKSTRIDE_SESSION_SECRET:sessionKey,HOOKSTRIDE_BACKEND_ORIGIN:"http://127.0.0.1:"+fixture.address().port},stdio:"inherit",
});
try{
  for(let i=0;;i++){if(i===120||child.exitCode!==null)throw Error("Next fixture failed");if(await fetch(origin+"/login").then(r=>r.ok,()=>false))break;await wait(250);}
  const a=origin+"/api/account/authenticator/backup-passkeys", r=origin+"/api/auth/mfa/recovery";
  const post=(url,body,cookie="",site=origin)=>fetch(url,{method:"POST",headers:{Origin:site,Cookie:cookie,"Content-Type":"application/json"},body:JSON.stringify(body)});
  assert.equal((await fetch(a)).status,401);
  assert.equal((await post(a,{action:"start",code:"123456"},session,"https://evil.invalid")).status,403);
  assert.equal((await post(a,{action:"start",code:"123456",extra:"forbidden"},session)).status,400);
  assert.equal((await post(r,{action:"start"},wrongProof)).status,401);
  assert.equal((await post(r,{action:"start",challenge:"attacker"},proof)).status,400);
  assert.equal((await post(r,{action:"start"},session)).status,401);
  let response=await fetch(a,{headers:{Cookie:session}});
  assert.deepEqual(await response.json(),{available:true,passkeys:[{id,created_at:"2026-12-21",last_used_at:null}]});
  enabled=false;
  response=await fetch(a,{headers:{Cookie:session}});
  assert.deepEqual(await response.json(),{available:false,passkeys:[]});
  response=await post(r,{action:"status"},proof);assert.deepEqual(await response.json(),{available:false});
  enabled=true;
  response=await post(a,{action:"start",code:"123456"},session);
  assert.deepEqual(await response.json(),{proof_id:id,publicKey:{challenge:primary}});
  const credential={id:"fixture",type:"public-key",response:{}};
  response=await post(a,{action:"complete",proof_id:id,credential},session);
  assert.deepEqual(await response.json(),{id});
  response=await post(a,{action:"revoke",id,code:"123456"},session);
  assert.deepEqual(await response.json(),{revoked:true});
  response=await post(r,{action:"start"},proof);
  assert.deepEqual(await response.json(),{proof_id:id,publicKey:{challenge:primary}});
  response=await post(r,{action:"verify",proof_id:id,credential},proof);
  assert.deepEqual(await response.json(),{proof_id:id,secret:key,uri:"otpauth://totp/fixture?secret="+key});
  response=await post(r,{action:"reenroll",proof_id:id,code:"123456"},proof);
  assert.deepEqual(await response.json(),{sign_in_again:true,recovery_codes:codes});
  assert.match(response.headers.get("cache-control"),/no-store/);
  assert.match(response.headers.get("set-cookie"),/hookstride_mfa_pending=;/);
  assert.match(response.headers.get("set-cookie"),/hookstride_web_session=;/);
  assert.equal(writes.filter(x=>x.path===recovery+"reenroll/").length,1);
  console.log("Backup passkey BFF exact primary proof, origin, scoped operations, no token leakage, one-time receipt and cookie invalidation passed.");
}finally{child.kill();fixture.close();}
