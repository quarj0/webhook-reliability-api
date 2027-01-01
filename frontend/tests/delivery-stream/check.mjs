// Actual BFF SSE relay over loopback Next and an isolated control API fixture.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { setTimeout as wait } from 'node:timers/promises';

const project='11111111-1111-4111-8111-111111111111';
const foreign='22222222-2222-4222-8222-222222222222';
const token='whrctl_fixture_only_sse';
let value='a'.repeat(64), revoked=false, unavailable=false, malformed=false, reads=0;
const fixture=createServer((req,res)=>{
  assert.equal(req.headers.authorization,'Bearer '+token);
  assert.equal(req.method,'GET');
  const path=new URL(req.url,'http://127.0.0.1');
  assert.equal(path.search,'');
  const send=(status,data)=>{res.writeHead(status,{'Content-Type':'application/json'});res.end(JSON.stringify(data));};
  if(path.pathname!==`/control/v2/projects/${project}/events/revision/`)return send(404,{});
  reads++;
  if(revoked)return send(401,{detail:'revoked'});
  if(unavailable)return send(409,{detail:'observation unavailable'});
  return send(200,malformed?{project:foreign,revision:value,payload:'not-for-browser'}:{project,revision:value});
});
const reserve=createServer().listen(0,'127.0.0.1');fixture.listen(0,'127.0.0.1');
await Promise.all([once(reserve,'listening'),once(fixture,'listening')]);const port=reserve.address().port;reserve.close();
const origin='http://127.0.0.1:'+port, sessionKey=randomBytes(32).toString('hex'),iv=randomBytes(12);
const cipher=createCipheriv('aes-256-gcm',createHash('sha256').update(sessionKey).digest(),iv);
const enc=Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt:Date.now()+3600000})),cipher.final()]);
const headers={Cookie:'hookstride_web_session='+Buffer.concat([iv,cipher.getAuthTag(),enc]).toString('base64url'),Origin:origin};
const server=spawn(process.execPath,['node_modules/next/dist/bin/next','dev','--hostname','127.0.0.1','--port',String(port)],{env:{...process.env,NEXT_TELEMETRY_DISABLED:'1',HOOKSTRIDE_SESSION_SECRET:sessionKey,HOOKSTRIDE_BACKEND_ORIGIN:'http://127.0.0.1:'+fixture.address().port},stdio:'inherit'});
const url=origin+'/api/dashboard/delivery-stream?project='+project;
try{
 for(let i=0;;i++){if(i===120||server.exitCode!==null)throw Error('Next fixture did not start');if(await fetch(origin+'/login').then(r=>r.ok,()=>false))break;await wait(250);}
 assert.equal((await fetch(url)).status,401);
 assert.equal((await fetch(url+'&project='+foreign,{headers})).status,400);
 assert.equal((await fetch(url,{headers:{...headers,Origin:'https://foreign.invalid','Sec-Fetch-Site':'cross-site'}})).status,403);
 assert.equal((await fetch(origin+'/api/dashboard/delivery-stream?project='+foreign,{headers})).status,404);
 malformed=true;assert.equal((await fetch(url,{headers})).status,503);malformed=false;
 const response=await fetch(url,{headers});assert.equal(response.status,200);assert.match(response.headers.get('content-type'),/^text\/event-stream/);assert.match(response.headers.get('cache-control'),/no-store/);
 const reader=response.body.getReader(),decoder=new TextDecoder();let buffer='';
 async function frame(name){
  const deadline=Date.now()+12000;
  while(!buffer.includes(`event: ${name}\ndata: {}\n\n`)){
   assert.ok(Date.now()<deadline,'missing '+name);
   const {done,value:chunk}=await Promise.race([reader.read(),wait(12000).then(()=>{throw Error('SSE timeout')})]);
   assert.equal(done,false);buffer+=decoder.decode(chunk,{stream:true});
  }
  assert.ok(!buffer.includes(value)&&!buffer.includes(token)&&!buffer.includes(project)&&!buffer.includes('not-for-browser'));
 }
 await frame('ready');value='b'.repeat(64);await frame('invalidate');revoked=true;await frame('denied');
 assert.equal((await reader.read()).done,true);revoked=false;
 // Losing only the change feed must allow polling instead of clearing history.
 const degraded=await fetch(url,{headers});
 const degradedReader=degraded.body.getReader();
 assert.match(decoder.decode((await degradedReader.read()).value),/event: ready/);
 unavailable=true;
 assert.match(decoder.decode((await degradedReader.read()).value),/event: unavailable/);
 assert.equal((await degradedReader.read()).done,true);unavailable=false;
 // Disconnect must not leave background sampled reads running.
 const aborted=new AbortController();const response2=await fetch(url,{headers,signal:aborted.signal});const reader2=response2.body.getReader();await reader2.read();const count=reads;aborted.abort();await wait(5600);assert.equal(reads,count);
 console.log('Delivery SSE actual relay: scope, opaque invalidation, revocation, disconnect and origin checks passed.');
}finally{server.kill('SIGTERM');fixture.close();await once(server,'exit').catch(()=>{});}
