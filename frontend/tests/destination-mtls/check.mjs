// Isolated actual Next BFF mTLS credential relay; synthetic credential material only.
import assert from "node:assert/strict";
import { spawn,spawnSync } from "node:child_process";
import {mkdtempSync,readFileSync,rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {X509Certificate} from "node:crypto";
import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { createServer } from "node:http";
import { once } from "node:events";
import { setTimeout as delay } from "node:timers/promises";

const workspace="22222222-2222-2222-2222-222222222222";
const project="11111111-1111-1111-1111-111111111111";
const destination="55555555-5555-5555-5555-555555555555";
const other="66666666-6666-6666-6666-666666666666";
const token="whrctl_fixture_not_a_real_token";
const root=`/control/v2/projects/${project}/destinations/${destination}/`;
const publicLeaf="-----BEGIN CERTIFICATE-----\nSYNTHETIC_PUBLIC_FIXTURE\n-----END CERTIFICATE-----";
const inboundRoot=`/control/v2/projects/${project}/mtls/inbound/`;
const inboundId="77777777-7777-7777-7777-777777777777";
const inboundToken="whmtls_"+"a".repeat(64);
const inboundCredential={id:inboundId,name:"QA client",masked_key:inboundToken.slice(0,15)+"…"+inboundToken.slice(-4),certificate_fingerprint:"b".repeat(64),certificate_expires_at:"2030-01-01T00:00:00Z",expires_at:"2029-01-01T00:00:00Z",created_at:"2026-01-01T00:00:00Z",revoked_at:null};
const temporary=mkdtempSync(join(tmpdir(),"hookstride-public-csr-relay-"));
const paths=Object.fromEntries(["key","csr","leaf"].map(name=>[name,join(temporary,name+".pem")]));
let csr,managedLeaf,managedFingerprint;
try {
  assert.equal(spawnSync("openssl",["req","-new","-newkey","rsa:2048","-nodes","-subj","/CN=Synthetic CSR fixture","-keyout",paths.key,"-out",paths.csr],{stdio:"ignore"}).status,0);
  assert.equal(spawnSync("openssl",["x509","-req","-in",paths.csr,"-signkey",paths.key,"-days","30","-out",paths.leaf],{stdio:"ignore"}).status,0);
  csr=readFileSync(paths.csr,"utf8");managedLeaf=readFileSync(paths.leaf,"utf8");
  managedFingerprint=new X509Certificate(managedLeaf).fingerprint256.replaceAll(":","").toLowerCase();
} finally {rmSync(temporary,{recursive:true,force:true});}
const managedReceipt={...inboundCredential,certificate_fingerprint:managedFingerprint,created_at:"2026-12-21T00:00:00Z",expires_at:"2027-01-20T00:00:00Z",certificate_expires_at:"2027-01-20T00:00:00Z"};
let managedResult="normal";
let inboundIssued=false,inboundWrong=false,inboundBadToken=false,inboundRevoked=false;
const fixtureCredential={certificate_pem:"SYNTHETIC_PUBLIC_FIXTURE",private_key_pem:"SYNTHETIC_PRIVATE_FIXTURE"};
let role="owner",projectVisible=true,transport="http",destinationId=destination,state="not_configured";
const calls=[];
const fixture=createServer(async(req,res)=>{
  assert.equal(req.headers.authorization,"Bearer "+token);
  const method=req.method,path=req.url;
  let raw="";for await(const chunk of req)raw+=chunk;
  const body=raw?JSON.parse(raw):null;calls.push({path,method,body});
  const send=(status,value)=>{res.writeHead(status,{"Content-Type":"application/json"});res.end(JSON.stringify(value));};
  if(path==="/control/v2/projects/?environment=production"&&method==="GET")return send(200,projectVisible?[{id:project,account_id:workspace,role,environment:"production",is_active:true}]:[]);
  if(path===root&&method==="GET")return send(200,{id:destinationId,transport});
  if(path===inboundRoot&&method==="GET")return send(200,{project_id:inboundWrong?other:project,environment:"production",entitled:true,runtime_available:false,credentials:inboundIssued?[{...inboundCredential,revoked_at:inboundRevoked?"2026-12-21T00:00:00Z":null,token:"MUST_NOT_RELAY"}]:[]});
  if(path===inboundRoot&&method==="POST"){
    if("csr_pem" in body){
      assert.deepEqual(body,{name:"QA client",csr_pem:csr,expires_days:30});
      if(managedResult==="unavailable")return send(503,{detail:"Signer unavailable"});
      const response={credential:{...managedReceipt},token:inboundToken,runtime_available:false,certificate_pem:managedLeaf};
      if(managedResult==="wrong-fingerprint")response.credential.certificate_fingerprint="f".repeat(64);
      if(managedResult==="wrong-name")response.credential.name="Other client";
      if(managedResult==="private")response.private_key_pem="MUST_NOT_RELAY";
      if(managedResult==="missing")delete response.certificate_pem;
      if(managedResult==="wrong-expiry")response.credential.certificate_expires_at="2027-02-01T00:00:00Z";
      return send(201,response);
    }
    assert.deepEqual(body,{name:"QA client",certificate_pem:publicLeaf,expires_days:90});
    inboundIssued=true;
    return send(201,{credential:inboundCredential,token:inboundBadToken?"whmtls_"+"b".repeat(64):inboundToken,runtime_available:false});
  }
  if(path===inboundRoot+"credentials/"+inboundId+"/"&&method==="DELETE"){
    inboundRevoked=true;
    return send(200,{...inboundCredential,id:inboundWrong?other:inboundId,revoked_at:"2026-12-21T00:00:00Z",token:"MUST_NOT_RELAY"});
  }
  if(path===root+"mtls/"){
    if(method==="PUT"){assert.deepEqual(body,fixtureCredential);state="prepared";}
    if(method==="DELETE")state="revoked";
    return send(200,{entitled:true,state,activation_available:false,delivery_authentication_enforced:false,
      fingerprint:state==="not_configured"?null:"a".repeat(64),valid_until:state==="not_configured"?null:"2030-01-01T00:00:00Z",updated_at:null,
      private_key_pem:"MUST_NOT_RELAY",certificate_pem:"MUST_NOT_RELAY"});
  }
  return send(404,{detail:"not found"});
});
const reservation=createServer().listen(0,"127.0.0.1");fixture.listen(0,"127.0.0.1");
await Promise.all([once(reservation,"listening"),once(fixture,"listening")]);
const port=reservation.address().port;reservation.close();const origin="http://127.0.0.1:"+port;
const secret=randomBytes(32).toString("hex"),iv=randomBytes(12),cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
const sealed=Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt:Date.now()+3600000})),cipher.final()]);
const headers={Origin:origin,Cookie:"hookstride_web_session="+Buffer.concat([iv,cipher.getAuthTag(),sealed]).toString("base64url"),"Content-Type":"application/json"};
const next=spawn(process.execPath,["node_modules/next/dist/bin/next","dev","--webpack","--hostname","127.0.0.1","--port",String(port)],{env:{...process.env,NEXT_TELEMETRY_DISABLED:"1",HOOKSTRIDE_SESSION_SECRET:secret,HOOKSTRIDE_BACKEND_ORIGIN:"http://127.0.0.1:"+fixture.address().port},stdio:"inherit"});
try{
  for(let i=0;;i++){if(i===120||next.exitCode!==null)throw Error("Next fixture unavailable");if(await fetch(origin+"/login").then(r=>r.ok,()=>false))break;await delay(250);}
  const url=origin+`/api/projects/${project}/destinations/${destination}/mtls`;
  const write=(payload=fixtureCredential,source=origin)=>fetch(url,{method:"PUT",headers:{...headers,Origin:source},body:JSON.stringify(payload)});
  assert.equal((await fetch(url)).status,401);
  assert.equal((await write(fixtureCredential,"https://foreign.invalid")).status,403);
  assert.equal(calls.length,0);
  role="viewer";assert.equal((await write()).status,403);role="owner";
  projectVisible=false;assert.equal((await write()).status,404);projectVisible=true;
  destinationId=other;assert.equal((await write()).status,404);destinationId=destination;
  transport="polling";assert.equal((await write()).status,404);
  assert.equal((await fetch(url,{headers})).status,404);
  assert.equal((await fetch(url,{method:"DELETE",headers})).status,404);transport="http";
  assert.equal((await write({...fixtureCredential,activate:true})).status,400);
  assert.equal((await write({...fixtureCredential,private_key_pem:"x".repeat(131073)})).status,400);
  assert.equal(calls.filter(c=>c.path.endsWith("/mtls/")).length,0);
  const status=await fetch(url,{headers});assert.equal(status.status,200);assert.equal(status.headers.get("cache-control"),"private, no-store");
  assert(!JSON.stringify(await status.json()).includes("MUST_NOT_RELAY"));
  const prepared=await write();assert.equal(prepared.status,200);const data=await prepared.json();
  assert.equal(data.state,"prepared");assert.equal(data.delivery_authentication_enforced,false);assert(!JSON.stringify(data).includes("MUST_NOT_RELAY"));
  const revoked=await fetch(url,{method:"DELETE",headers});assert.equal(revoked.status,200);assert.equal((await revoked.json()).state,"revoked");
  assert.equal(calls.filter(c=>c.path.endsWith("/mtls/")&&c.method==="PUT").length,1);
  assert.equal(calls.filter(c=>c.path.endsWith("/mtls/")&&c.method==="DELETE").length,1);
  const inbound=origin+`/api/projects/${project}/mtls/inbound`;
  const credentialRequest={name:"QA client",certificate_pem:publicLeaf,expires_days:90};
  const issue=(payload=credentialRequest,source=origin)=>fetch(inbound,{method:"POST",headers:{...headers,Origin:source},body:JSON.stringify(payload)});
  const revokeInbound=()=>fetch(inbound+"/credentials/"+inboundId,{method:"DELETE",headers});
  assert.equal((await fetch(inbound)).status,401);
  assert.equal((await issue(credentialRequest,"https://foreign.invalid")).status,403);
  role="viewer";assert.equal((await issue()).status,403);role="owner";
  projectVisible=false;assert.equal((await issue()).status,404);projectVisible=true;
  assert.equal((await issue({...credentialRequest,private_key_pem:"MUST_NOT_SEND"})).status,400);
  assert.equal((await issue({...credentialRequest,certificate_pem:publicLeaf+"\n-----BEGIN PRIVATE KEY-----"})).status,400);
  assert.equal((await issue({...credentialRequest,expires_days:366})).status,400);
  inboundWrong=true;assert.equal((await fetch(inbound,{headers})).status,503);inboundWrong=false;
  const preparedInbound=await issue();assert.equal(preparedInbound.status,201);assert.equal((await preparedInbound.json()).token,inboundToken);
  const statusInbound=await fetch(inbound,{headers});assert.equal(statusInbound.status,200);const metadata=await statusInbound.json();
  assert.equal(metadata.project_id,project);assert.equal(metadata.runtime_available,false);assert(!JSON.stringify(metadata).includes(inboundToken));assert(!JSON.stringify(metadata).includes("MUST_NOT_RELAY"));
  inboundBadToken=true;assert.equal((await issue()).status,503);inboundBadToken=false;
  inboundWrong=true;assert.equal((await revokeInbound()).status,503);inboundWrong=false;
  const revokedInbound=await revokeInbound();assert.equal(revokedInbound.status,200);const revokedMetadata=await revokedInbound.json();assert.equal(revokedMetadata.id,inboundId);assert(revokedMetadata.revoked_at);assert(!JSON.stringify(revokedMetadata).includes("MUST_NOT_RELAY"));
  const managedRequest={name:"QA client",csr_pem:csr,expires_days:30};
  const priorCSR=calls.filter(c=>c.path===inboundRoot&&c.method==="POST").length;
  assert.equal((await issue({...managedRequest,certificate_pem:publicLeaf})).status,400);
  assert.equal((await issue({...managedRequest,expires_days:31})).status,400);
  assert.equal((await issue({...managedRequest,private_key_pem:"MUST_NOT_SEND"})).status,400);
  assert.equal((await issue({...managedRequest,csr_pem:csr+"-----BEGIN PRIVATE KEY-----"})).status,400);
  assert.equal((await issue({...managedRequest,csr_pem:"-----BEGIN CERTIFICATE REQUEST-----\n"+"A".repeat(17000)+"\n-----END CERTIFICATE REQUEST-----"})).status,400);
  role="viewer";assert.equal((await issue(managedRequest)).status,403);role="owner";
  projectVisible=false;assert.equal((await issue(managedRequest)).status,404);projectVisible=true;
  assert.equal(calls.filter(c=>c.path===inboundRoot&&c.method==="POST").length,priorCSR);
  for(const status of ["wrong-fingerprint","wrong-name","private","missing","wrong-expiry","unavailable"]){
    managedResult=status;const rejected=await issue(managedRequest);assert.equal(rejected.status,503);
    assert(!JSON.stringify(await rejected.json()).includes(inboundToken));
  }
  managedResult="normal";const managed=await issue(managedRequest);
  assert.equal(managed.status,201);assert.equal(managed.headers.get("cache-control"),"private, no-store");
  assert.deepEqual(await managed.json(),{credential:managedReceipt,token:inboundToken,runtime_available:false,certificate_pem:managedLeaf});
  assert.equal(calls.filter(c=>c.path===inboundRoot&&c.method==="POST").length,priorCSR+7);
  console.log("mTLS BFF verifies outbound HTTP and inbound project scope, exact session/origin, bounded inputs, one-time validated token, redacted credential response and dormant runtime.");
}finally{next.kill();fixture.close();}
