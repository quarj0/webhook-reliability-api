// Prove the exact pinned deployment tool's optional runtime secret contract.
// All credentials, Worker names, and HTTP responses are synthetic and loopback-only.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createServer} from 'node:http';
import {once} from 'node:events';
import {mkdtemp,mkdir,writeFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';

const require=createRequire(import.meta.url);
const cfPackage=require.resolve('cf/package.json');
const cfRequire=createRequire(cfPackage);
const cfBin=resolve(cfPackage,'../bin/cf');
const {Miniflare,convertV4MiniflareOptions}=await import(pathToFileURL(cfRequire.resolve('miniflare')).href);
const secretName='HOOKSTRIDE_LOGIN_METADATA_SECRET';
const sessionName='HOOKSTRIDE_SESSION_SECRET';
const googleNames=['GOOGLE_OAUTH_CLIENT_ID','GOOGLE_OAUTH_CLIENT_SECRET'];
const workerName='optional-secret-fixture';
const versionId='11111111-1111-4111-8111-111111111111';
const configKeys=['HOOKSTRIDE_CF_ENV','HOOKSTRIDE_CF_WORKER_NAME','HOOKSTRIDE_LOGIN_METADATA_ENABLED'];
const priorEnv=Object.fromEntries(configKeys.map(key=>[key,process.env[key]]));
for(const variant of [false,true]){
  process.env.HOOKSTRIDE_CF_ENV='dev';process.env.HOOKSTRIDE_CF_WORKER_NAME='hookstride-dev';
  // A stale build variable must no longer affect the deployment descriptor.
  if(variant)process.env.HOOKSTRIDE_LOGIN_METADATA_ENABLED='1';else delete process.env.HOOKSTRIDE_LOGIN_METADATA_ENABLED;
  const {default:cfg}=await import(`../../cloudflare.config.ts?old-flag=${variant}`);
  assert.equal(cfg.worker.name,'hookstride-dev');
  assert.equal(cfg.worker.env[secretName],undefined);
  assert.deepEqual(cfg.worker.env[sessionName],{type:'secret'});
  for(const name of googleNames)assert.equal(cfg.worker.env[name],undefined);
  assert.equal(cfg.worker.env.HOOKSTRIDE_LOGIN_METADATA_EDGE.value,'cloudflare');
}
process.env.HOOKSTRIDE_CF_ENV='production';process.env.HOOKSTRIDE_CF_WORKER_NAME='webhook-reliability-api';
const {default:productionConfig}=await import('../../cloudflare.config.ts?oauth-production');
for(const name of googleNames)assert.deepEqual(productionConfig.worker.env[name],{type:'secret'});
for(const name of configKeys){
  if(priorEnv[name]===undefined)delete process.env[name];else process.env[name]=priorEnv[name];
}
const root=await mkdtemp(join(tmpdir(),'hookstride-cf-secret-fixture-'));
const output=join(root,'.cloudflare/output/v0');
const workerDir=join(output,'workers/default');
await mkdir(join(workerDir,'bundle'),{recursive:true});
await writeFile(join(output,'config.json'),JSON.stringify({buildContext:{isPreview:false}}));
await writeFile(join(workerDir,'worker.config.json'),JSON.stringify({
  name:workerName,compatibilityDate:'2026-10-23',compatibilityFlags:['nodejs_compat'],env:{[sessionName]:{type:'secret'}},
  manifest:{type:'complete',mainModule:'worker.js',modules:{'worker.js':{type:'esm'}}},
}));
await writeFile(join(workerDir,'bundle/worker.js'),'export default { fetch() { return new Response("fixture"); } };');
const guard=join(root,'network-guard.mjs');
await writeFile(guard,`const original=globalThis.fetch;globalThis.fetch=(input,init)=>{const url=new URL(typeof input==='string'||input instanceof URL?input:input.url);if(url.hostname!=='127.0.0.1')throw Error('Non-loopback fetch denied in fixture');return original(input,init);};`);
let metadata,withOptional=false;
const server=createServer(async(req,res)=>{
  try {
    const path=new URL(req.url,'http://127.0.0.1').pathname;
    const parts=[];for await(const chunk of req)parts.push(chunk);
    if(req.headers['content-type']?.includes('multipart/form-data')){
      const form=await new Response(Buffer.concat(parts),{headers:{'content-type':req.headers['content-type']}}).formData();
      metadata=JSON.parse(form.get('metadata'));
    }
    const bindings=[{name:sessionName,type:'secret_text'},...(withOptional?[secretName,...googleNames].map(name=>({name,type:'secret_text'})):[])];
    let result;
    if(path.endsWith(`/workers/services/${workerName}`))result={id:workerName,default_environment:{environment:'production',script:{id:workerName,tag:'fixture-tag',last_deployed_from:'wrangler',compatibility_date:'2026-10-23'}}};
    else if(path.endsWith(`/${workerName}/secrets`))result=bindings;
    else if(path.endsWith(`/${workerName}/settings`))result={bindings};
    else if(path.endsWith(`/${workerName}/versions`)&&req.method==='POST')result={id:versionId,metadata:{created_on:'2026-12-21T00:00:00Z'},startup_time_ms:1,resources:{script:{handlers:['fetch']}}};
    else if(path.endsWith(`/${workerName}/deployments`))result=req.method==='POST'?{id:'fixture-deployment',versions:[]}:{deployments:[]};
    else if(path.endsWith(`/${workerName}/script-settings`))result={};
    else if(path.endsWith(`/workers/workers/${workerName}`))result={id:workerName,name:workerName,subdomain:{enabled:false,previews_enabled:false}};
    else if(path.endsWith(`/${workerName}/subdomain`))result={enabled:false,previews_enabled:false};
    else if(path.endsWith('/workers/subdomain'))result={subdomain:'fixture'};
    else throw new Error(`Unexpected loopback endpoint ${req.method} ${path}`);
    res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({success:true,errors:[],messages:[],result}));
  }catch{res.writeHead(500,{'content-type':'application/json'});res.end(JSON.stringify({success:false,errors:[{code:999,message:'Synthetic fixture request rejected'}],messages:[]}));}
});
server.listen(0,'127.0.0.1');await once(server,'listening');
try {
  for(const configured of [false,true]){
    withOptional=configured;metadata=undefined;
    const child=spawn(process.execPath,[cfBin,'deploy','--prebuilt'],{cwd:root,env:{
      PATH:process.env.PATH,HOME:root,XDG_CONFIG_HOME:root,CI:'1',CF_SEND_TELEMETRY:'false',WRANGLER_SEND_METRICS:'false',DO_NOT_TRACK:'1',
      CLOUDFLARE_API_TOKEN:'fixture-only-not-real',CLOUDFLARE_ACCOUNT_ID:'00000000000000000000000000000000',
      CLOUDFLARE_API_BASE_URL:`http://127.0.0.1:${server.address().port}/client/v4`,NODE_OPTIONS:`--import=${guard}`,
    },stdio:['ignore','pipe','pipe']});
    let outputText='';child.stdout.on('data',part=>outputText+=part);child.stderr.on('data',part=>outputText+=part);
    const timeout=setTimeout(()=>child.kill(),30_000);
    try{const [code]=await once(child,'exit');assert.equal(code,0,outputText);}finally{clearTimeout(timeout);}
    assert.ok(metadata,'Pinned CLI must send a version upload');
    assert.ok(metadata.keep_bindings?.includes('secret_text'),'Optional encrypted runtime bindings must be retained');
    assert.ok(metadata.bindings?.some(binding=>binding.name===sessionName&&binding.type==='inherit'),'Required session secret must still be inherited');
    for(const name of [secretName,...googleNames]){
      assert.ok(!metadata.bindings?.some(binding=>binding.name===name),'Optional secret must not be a required or embedded binding');
    }
  }
  // With the real compatibility date and nodejs_compat, a bound runtime secret
  // is available through process.env even without a config declaration.
  for(const configured of [false,true]){
    const synthetic='synthetic-runtime-secret-not-a-real-key';
    const optionalNames=[secretName,...googleNames];
    const runtime=new Miniflare(convertV4MiniflareOptions({name:"metadata-runtime-fixture",modules:true,script:`export default {fetch(request,env){return Response.json(${JSON.stringify(optionalNames)}.map(name=>({name,present:typeof process.env[name]==='string',same:process.env[name]===env[name]})))}}`,compatibilityDate:'2026-10-23',compatibilityFlags:['nodejs_compat'],bindings:configured?Object.fromEntries(optionalNames.map(name=>[name,synthetic])):{}}));
    try{const response=await runtime.dispatchFetch('http://fixture.invalid/');assert.deepEqual(await response.json(),optionalNames.map(name=>({name,present:configured,same:true})));}finally{await runtime.dispose();}
  }
  console.log('Pinned cf deployment preserves optional encrypted runtime bindings whether previously set or absent; required session binding retained; compatible Worker sees runtime secret without build flag. No live API or credentials.');
}finally{server.close();await rm(root,{recursive:true,force:true});}
