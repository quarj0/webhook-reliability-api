// Actual Next login/BFF entrypoints against loopback-only fixtures.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createCipheriv, createHash, createHmac, randomBytes } from 'node:crypto';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { resolve } from 'node:path';
import { setTimeout as wait } from 'node:timers/promises';
import { readFile } from 'node:fs/promises';
import { stripTypeScriptTypes } from 'node:module';
import { browserLoginHeaders, cloudflareVisitorIp, observedUserAgent, publicSessionIp } from '../../src/lib/login-metadata-values.ts';

// Exercise the actual relay allowlist, with only the framework server-only
// marker removed for this standalone test. No valid relay call is made here.
const relaySource=stripTypeScriptTypes((await readFile(new URL('../../src/lib/backend.ts',import.meta.url),'utf8')).replace('import "server-only";',''));
const {djangoFetch}=await import('data:text/javascript;base64,'+Buffer.from(relaySource).toString('base64'));
for(const options of [{}, {method:'GET'}, {method:'PUT'}, {method:'DELETE'}, {method:'post'}])
  await assert.rejects(djangoFetch('/control/v2/security/sessions/metadata/',options),/Unsupported backend endpoint/);
for(const endpoint of ['/control/v2/security/sessions/metadata/?extra=1','/control/v2/security/sessions/','/control/v2/auth/email/verify/'])
  await assert.rejects(djangoFetch(endpoint,{method:'POST'}),/Unsupported backend endpoint/);

const ua = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/537.36 Version/17.0 Mobile Safari/537.36';
const edge = 'https://hookstride-dev.quarjoba.workers.dev';
const edgeRequest = (extra={}) => ({ url:edge+'/api/auth/verify', headers:new Headers({
  host:'hookstride-dev.quarjoba.workers.dev','cf-connecting-ip':'1.1.1.1',...extra,
}) });
assert.equal(cloudflareVisitorIp(edgeRequest(), 'cloudflare', edge),'1.1.1.1');
assert.equal(cloudflareVisitorIp(edgeRequest(), undefined, edge),null);
assert.equal(cloudflareVisitorIp({...edgeRequest(),url:'https://example.invalid/api/auth/verify'},'cloudflare',edge),null);
for (const extra of [{'cf-worker':'other.example'}, {host:'example.invalid'},
  {'cf-connecting-ip':'2a06:98c0:3600::103'},{'cf-connecting-ip':'10.0.8.7'},
  {'cf-connecting-ip':'1.1.1.1, 8.8.8.8'},{'cf-connecting-ip':'','x-forwarded-for':'1.1.1.1'}])
  assert.equal(cloudflareVisitorIp(edgeRequest(extra),'cloudflare',edge),null);
assert.equal(publicSessionIp('1.1.1.1','api_peer'),null);
assert.equal(publicSessionIp('10.0.8.7','frontend_edge'),null);
assert.equal(publicSessionIp('2606:4700:4700::1111','frontend_edge'),'2606:4700:4700::1111');
assert.equal(observedUserAgent(new Headers({'user-agent':'x'.repeat(513)})),null);
assert.deepEqual([...browserLoginHeaders(new Request(edge,{headers:{'user-agent':ua,'cf-connecting-ip':'8.8.8.8','x-forwarded-for':'1.1.1.1'}}))], [['user-agent',ua]]);

const withoutSecret = process.argv.includes('--without-secret');
const key = randomBytes(32).toString('hex');
const cookieKey = randomBytes(32).toString('hex');
const challenge = 'a'.repeat(40);
const tokens = { email:'whrctl_email_fixture_token', complete:'whrctl_mfa_fixture_token', defer:'whrctl_defer_fixture_token', google:'whrctl_google_fixture_token', settings:'whrctl_settings_fixture_token' };
const expires = new Date(Date.now()+3600000).toISOString();
const publicIdentity = '70ab5928-40d4-4d30-8f20-9f75851fc912';
const profile = {id:7,public_id:publicIdentity,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User',date_joined:'2026-12-01T12:00:00Z',authentication_method:'email_code'};
let emailMode = 'direct', metadataStatus = 204, metadata = [], loginRequests=[], oauthNonce;
function seal(value) {
  const iv=randomBytes(12),cipher=createCipheriv('aes-256-gcm',createHash('sha256').update(cookieKey).digest(),iv);
  const ciphertext=Buffer.concat([cipher.update(JSON.stringify(value)),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),ciphertext]).toString('base64url');
}
const sessionCookie = 'hookstride_web_session='+seal({version:1,token:tokens.email,expiresAt:Date.now()+600000});
const pendingCookie = (enrollmentRequired=false,canSkip=false)=>'hookstride_mfa_pending='+seal({challenge,enrollmentRequired,canSkip,expiresAt:Date.now()+300000});
function headerCookie(response,name) {
  const item=response.headers.getSetCookie().find(v=>v.startsWith(name+'='));
  assert.ok(item,`missing ${name}`); return item.split(';')[0];
}
const fixture=createServer(async(req,res)=>{
  const url=new URL(req.url,'http://127.0.0.1');
  const send=(status,data,extra={})=>{res.writeHead(status,{'Content-Type':'application/json',...extra});res.end(status===204?undefined:JSON.stringify(data));};
  let raw='';for await(const chunk of req) raw+=chunk;
  if (url.pathname === '/control/v2/security/sessions/metadata/') {
    const token=req.headers.authorization?.replace(/^Bearer /,'');
    assert.ok(Object.values(tokens).includes(token));
    const data=JSON.parse(raw);
    assert.deepEqual(Object.keys(data).sort(),['ip','timestamp','user_agent']);
    assert.equal(data.ip,null,'local server must ignore spoofable CF/forwarded headers');
    assert.equal(data.user_agent,ua);
    assert.ok(Math.abs(data.timestamp - Math.floor(Date.now()/1000)) <= 10);
    const hash=createHash('sha256').update(token).digest('hex');
    const expected=createHmac('sha256',key).update(`hookstride-login-metadata:v1\n${hash}\n`).update(raw).digest('hex');
    assert.equal(req.headers['x-hookstride-login-metadata-signature'],expected);
    assert.equal(req.headers['cf-connecting-ip'],undefined);
    metadata.push(token);return send(metadataStatus,{});
  }
  const loginPath = {
    '/control/v1/auth/email/verify/':'email','/control/v1/auth/mfa/complete/':'complete',
    '/control/v1/auth/mfa/defer/':'defer','/control/v1/auth/google/verify/':'google',
    '/control/v1/security/authenticator/disable/':'settings',
  }[url.pathname];
  if (loginPath) {
    assert.equal(req.headers['user-agent'],ua);
    assert.equal(req.headers['cf-connecting-ip'],undefined);
    assert.notEqual(req.headers['x-forwarded-for'],'9.9.9.9');
    if (loginPath==='google') assert.deepEqual(JSON.parse(raw),{id_token:'fixture-only-id-token',nonce:oauthNonce,signup:true});
    loginRequests.push(loginPath);
    if (loginPath==='email'&&emailMode==='challenge') return send(202,{requires_mfa:true,enrollment_required:true,can_skip_enrollment:true,challenge});
    if (loginPath==='email'&&emailMode==='fail') return send(400,{detail:'Invalid code'});
    return send(200,{token:tokens[loginPath],expires_at:expires,user:profile});
  }
  if (req.method==='OPTIONS') return send(200,{},{Allow:'GET, POST, PATCH, DELETE, OPTIONS'});
  if (url.pathname==='/control/v2/me/') return send(200,{user:profile});
  if (url.pathname==='/control/v2/security/sessions/') {
    const row=(n,source,ip)=>({id:`${n}${n}${n}${n}${n}${n}${n}${n}-1111-1111-1111-111111111111`,current:n===1,device:n===1?'Safari on iOS/iPadOS':null,ip,metadata_source:source,last_active:null,created_at:expires,expires_at:expires});
    return send(200,{sessions:[row(1,'frontend_edge','1.1.1.1'),row(2,'api_peer','10.0.8.7'),row(3,'api_peer','8.8.8.8'),row(4,'frontend_edge','192.168.1.1')],has_more:false,next_page:null});
  }
  return send(404,{});
});
const reserve=createServer().listen(0,'127.0.0.1');fixture.listen(0,'127.0.0.1');
await Promise.all([once(reserve,'listening'),once(fixture,'listening')]);
const port=reserve.address().port;reserve.close();const origin='http://127.0.0.1:'+port;
const preload=resolve('tests/login-session-metadata/oauth-fixture.cjs');
const server=spawn(process.execPath,['node_modules/next/dist/bin/next','dev','--webpack','--hostname','127.0.0.1','--port',String(port)],{
  env:{...process.env,NEXT_TELEMETRY_DISABLED:'1',NODE_OPTIONS:[process.env.NODE_OPTIONS,`--require=${preload}`].filter(Boolean).join(" "),HOOKSTRIDE_SESSION_SECRET:cookieKey,HOOKSTRIDE_LOGIN_METADATA_SECRET:withoutSecret ? '' : key,HOOKSTRIDE_LOGIN_METADATA_EDGE:'',HOOKSTRIDE_BACKEND_ORIGIN:'http://127.0.0.1:'+fixture.address().port,HOOKSTRIDE_PUBLIC_SITE_ORIGIN:'https://hookstride.com',HOOKSTRIDE_GOOGLE_REDIRECT_URI:origin+'/api/auth/google/callback',GOOGLE_OAUTH_CLIENT_ID:'fixture-client',GOOGLE_OAUTH_CLIENT_SECRET:'fixture-secret'},stdio:'inherit',
});
server.once("exit",(code,signal)=>{if(code!==0 && signal!=="SIGTERM") console.error("Login fixture server exited",{code,signal});});
const requestHeaders={Origin:origin,'Content-Type':'application/json','User-Agent':ua,'CF-Connecting-IP':'8.8.8.8','X-Forwarded-For':'9.9.9.9'};
const post=(path,data,cookie)=>fetch(origin+path,{method:'POST',headers:{...requestHeaders,...(cookie?{Cookie:cookie}:{})},body:JSON.stringify(data),redirect:'manual'});
try {
  for(let attempt=0;;attempt++){
    if(attempt===120||server.exitCode!==null)throw Error('Next login fixture did not start');
    if(await fetch(origin+'/login').then(r=>r.ok,()=>false))break;await wait(250);
  }
  if (withoutSecret) {
    const response=await post('/api/auth/verify',{challenge,code:'12345678'});
    assert.equal(response.status,200);headerCookie(response,'hookstride_web_session');
    assert.deepEqual(metadata,[]);assert.deepEqual(loginRequests,['email']);
    console.log('Login succeeds with absent optional runtime metadata secret; no attestation attempted.');
  } else {
  let response=await post('/api/auth/verify',{challenge,code:'12345678'});
  assert.equal(response.status,200);headerCookie(response,'hookstride_web_session');
  const loginPayload=await response.json();
  assert.equal(loginPayload.user.id,7);
  assert.equal(loginPayload.user.public_id,publicIdentity);
  assert.ok(!JSON.stringify(loginPayload).includes(tokens.email)); assert.deepEqual(metadata,[tokens.email]);
  emailMode='challenge';response=await post('/api/auth/verify',{challenge,code:'12345678'});
  assert.equal(response.status,200);assert.equal((await response.json()).requires_mfa,true);
  assert.deepEqual(metadata,[tokens.email]);
  const pending=headerCookie(response,'hookstride_mfa_pending');
  response=await post('/api/auth/mfa/complete',{skip:true},pending);
  assert.equal(response.status,200);headerCookie(response,'hookstride_web_session');assert.equal(metadata.at(-1),tokens.defer);
  response=await post('/api/auth/mfa/complete',{code:'123456'},pendingCookie());
  assert.equal(response.status,200);headerCookie(response,'hookstride_web_session');assert.equal(metadata.at(-1),tokens.complete);
  response=await post('/api/auth/mfa/settings',{action:'disable',code:'123456'},sessionCookie);
  assert.equal(response.status,200);assert.equal(metadata.at(-1),tokens.settings);
  // Exercise the real OAuth start and callback end to end with synthetic
  // Google exchange and v1 Django auth fixtures, never the external provider.
  response=await fetch(origin+'/api/auth/google/start?intent=signup',{redirect:'manual'});
  assert.equal(response.status,307);
  const authorization=new URL(response.headers.get('location'));
  assert.equal(authorization.origin,'https://accounts.google.com');
  assert.equal(authorization.searchParams.get('redirect_uri'),origin+'/api/auth/google/callback');
  assert.equal(authorization.searchParams.get('code_challenge_method'),'S256');
  oauthNonce=authorization.searchParams.get('nonce');
  const state=authorization.searchParams.get('state');
  assert.ok(oauthNonce && state);
  const oauthCookie=headerCookie(response,'hookstride_google_oauth');
  const callback=origin+'/api/auth/google/callback?'+new URLSearchParams({state,code:'fixture-code'});
  response=await fetch(callback,{headers:{...requestHeaders,Cookie:oauthCookie},redirect:'manual'});
  assert.equal(response.status,307);headerCookie(response,'hookstride_web_session');assert.equal(metadata.at(-1),tokens.google);
  // A wrong OAuth state cannot initiate a token exchange or create a session.
  const foreignState={state:'fixture-state',nonce:'fixture-nonce',verifier:'fixture-verifier',redirectUri:'https://hookstride.com/api/auth/google/callback',createdAt:Date.now()};
  response=await fetch(origin+'/api/auth/google/callback?state=wrong-state&code=fixture-code',{headers:{...requestHeaders,Cookie:'hookstride_google_oauth='+seal(foreignState)},redirect:'manual'});
  assert.equal(response.status,307);
  assert.match(new URL(response.headers.get('location')).searchParams.get('google_error'),/Invalid Google sign-in state/);
  assert.ok(!response.headers.getSetCookie().some(item=>item.startsWith('hookstride_web_session=')));
  emailMode='fail';const prior=metadata.length;
  response=await post('/api/auth/verify',{challenge,code:'12345678'});assert.equal(response.status,400);assert.equal(metadata.length,prior);
  emailMode='direct';metadataStatus=403;response=await post('/api/auth/verify',{challenge,code:'12345678'});
  assert.equal(response.status,200);headerCookie(response,'hookstride_web_session');assert.equal(metadata.at(-1),tokens.email);
  assert.deepEqual(loginRequests,['email','email','defer','complete','settings','google','email','email']);
  console.log('Login metadata: email, deferred/completed MFA, Google callback, MFA replacement, rejected login, optional failure; no external network or credentials.');
  }
} finally {server.kill();fixture.close();}
