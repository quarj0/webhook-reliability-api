// Hermetic actual Next route, real cookies, no external network.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { setTimeout as wait } from 'node:timers/promises';

const project = '11111111-1111-1111-1111-111111111111';
const account = '22222222-2222-2222-2222-222222222222';
const id = '33333333-3333-3333-3333-333333333333';
const rotatedId = '44444444-4444-4444-4444-444444444444';
const token = 'whrctl_fixture_test_only_session_token';
const scopedKey = 'whrks_' + 'a'.repeat(16) + '_' + 'b'.repeat(43);
const legacyKey = 'whrk_' + 'c'.repeat(16) + '_' + 'd'.repeat(43);
const root = '/control/v2/projects/' + project + '/api-keys/';
const allScopes = [
  'alerts:read','alerts:write','destinations:read','destinations:write',
  'events:read','events:replay','events:write','metrics:read','routes:read',
  'routes:write','sources:read','sources:write','usage:read',
];
let enabled = false, catalogVersion = 1, duplicateCatalog = false;
let role = 'developer', mismatch = false, writes = [], keys = [];
const fixture = createServer(async (req, res) => {
  assert.equal(req.headers.authorization, 'Bearer ' + token);
  const url = new URL(req.url, 'http://127.0.0.1');
  const send = (status, data, headers = {}) => {
    res.writeHead(status, { 'Content-Type':'application/json', ...headers });
    res.end(JSON.stringify(data));
  };
  if (url.pathname === '/control/v2/projects/') {
    return url.searchParams.get('environment') === 'production'
      ? send(200, [{id:project,account_id:account,name:'Fixture',slug:'fixture',role,environment:'production',is_active:true}],{'X-Hookstride-Project-Environment':'v1:production'})
      : send(400, {environment:['Invalid']});
  }
  if (req.method === 'OPTIONS') return send(200, {}, { Allow:'GET, POST, DELETE, OPTIONS' });
  if (url.pathname === root + 'scopes/') {
    const scopes = catalogVersion === 2
      ? allScopes.map(scope=>({id:scope,description:scope,
          available:enabled && (!scope.startsWith('alerts:') || role==='owner')}))
      : [
          {id:'events:read',description:'read',available:enabled},
          {id:'events:write',description:'write',available:enabled},
          {id:'events:replay',description:'replay',available:false},
          {id:'alerts:write',description:'alerts',available:true},
        ];
    if (duplicateCatalog) scopes.push(scopes[0]);
    return send(200,{version:catalogVersion, scoped_issuance_available:enabled, secret:scopedKey,
      scopes:[...scopes,{id:'secrets:rotate',description:'unknown',available:true}]});
  }
  if (url.pathname === root && req.method === 'GET') return send(200, keys,{'X-Hookstride-API-Key-Edit':'1'});
  if (url.pathname === root && req.method === 'POST') {
    let raw=''; for await(const chunk of req) raw+=chunk;
    const body=JSON.parse(raw); writes.push(body);
    const expected = body.scopes ?? null;
    const api_key={id,name:body.name,scopes:expected,is_active:true,masked_key:'fixture…1234'};
    keys=[api_key];
    return send(201, {api_key:mismatch ? {...api_key,scopes:null} : api_key,
      key:mismatch ? legacyKey : expected ? scopedKey : legacyKey, ignored_secret:'not-for-user'});
  }
  if (url.pathname === root+id+'/rotate/' && req.method==='POST') {
    let raw=''; for await(const chunk of req) raw+=chunk;
    const body=JSON.parse(raw); writes.push(body);
    const key={...keys[0],id:rotatedId}; keys=[key];
    return send(201,{api_key:mismatch ? {...key,scopes:null} : key,key:mismatch ? legacyKey : scopedKey});
  }
  if (url.pathname.startsWith(root) && url.pathname.endsWith('/delete/') && req.method==='POST') {
    const keyId=url.pathname.slice(root.length,-'/delete/'.length);
    let raw=''; for await(const chunk of req) raw+=chunk;
    writes.push({delete:keyId,body:JSON.parse(raw)});
    if (!keys.some(k=>k.id===keyId)) return send(404,{});
    keys=keys.filter(k=>k.id!==keyId);res.writeHead(204);res.end();return;
  }
  return send(404,{});
});
const reserve = createServer().listen(0,'127.0.0.1');
fixture.listen(0,'127.0.0.1');
await Promise.all([once(reserve,'listening'),once(fixture,'listening')]);
const port = reserve.address().port; reserve.close();
const origin='http://127.0.0.1:'+port;
const sessionKey=randomBytes(32).toString('hex'), iv=randomBytes(12);
const cipher=createCipheriv('aes-256-gcm',createHash('sha256').update(sessionKey).digest(),iv);
const session=Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt:Date.now()+3600000})),cipher.final()]);
const headers={Origin:origin,Cookie:'hookstride_web_session='+Buffer.concat([iv,cipher.getAuthTag(),session]).toString('base64url'),'Content-Type':'application/json'};
const server=spawn(process.execPath,['node_modules/next/dist/bin/next','dev','--hostname','127.0.0.1','--port',String(port)],{
  env:{...process.env,NEXT_TELEMETRY_DISABLED:'1',HOOKSTRIDE_SESSION_SECRET:sessionKey,HOOKSTRIDE_BACKEND_ORIGIN:'http://127.0.0.1:'+fixture.address().port},
  stdio:'inherit',
});
try {
  for(let i=0;;i++){
    if(i===120||server.exitCode!==null)throw Error('Next fixture did not start');
    if(await fetch(origin+'/login').then(r=>r.ok,()=>false))break;
    await wait(250);
  }
  const url=origin+'/api/dashboard/live';
  const post=(body)=>fetch(url,{headers,method:'POST',body:JSON.stringify(body)});
  const create=(extra={})=>post({key_action:'create',project_id:project,name:'Scoped fixture',expires_days:30,...extra});
  const scopeInventory=async()=>{
    let response=await fetch(url+'?section=security&project='+project,{headers});
    assert.equal(response.status,200);
    return await response.json();
  };
  let snapshot=await scopeInventory();
  assert.equal(snapshot.catalog.scoped_issuance_available,false);
  assert.doesNotMatch(JSON.stringify(snapshot),new RegExp(scopedKey));
  assert.equal((await create({scopes:['events:read']})).status,409);
  assert.equal(writes.length,0);
  enabled=true;
  snapshot=await scopeInventory();
  assert.deepEqual(snapshot.catalog.scopes.filter(s=>s.available).map(s=>s.id),['events:read','events:write']);
  for(const scopes of [[],['events:read','events:read'],null,['unknown'],['secrets:rotate']])
    assert.equal((await create({scopes})).status,400);
  assert.equal((await create({scopes:['events:replay']})).status,409);
  assert.equal((await create({scopes:['alerts:write']})).status,409);
  assert.equal((await create({project_id:account,scopes:['events:read']})).status,404);
  role='viewer';
  assert.equal((await create({scopes:['events:read']})).status,403);
  role='owner';
  assert.equal(writes.length,0);
  let response=await create({scopes:['events:write','events:read']});
  assert.equal(response.status,201);
  assert.deepEqual(await response.json(),{id,key:scopedKey});
  assert.deepEqual(writes.at(-1),{name:'Scoped fixture',expires_days:30,scopes:['events:read','events:write']});
  assert.equal((await scopeInventory()).keys[0].scopes.join(','),'events:read,events:write');
  response=await post({key_action:'rotate',project_id:project,key_id:id});
  assert.equal(response.status,201);
  assert.deepEqual(await response.json(),{id:rotatedId,key:scopedKey});
  mismatch=true;
  response=await create({scopes:['events:read']});
  assert.equal(response.status,503);
  assert.doesNotMatch(await response.text(),new RegExp(legacyKey));
  mismatch=false;
  response=await create();
  assert.equal(response.status,201);
  assert.deepEqual(await response.json(),{id,key:legacyKey});
  assert.equal('scopes' in writes.at(-1),false);
  catalogVersion=2; role='developer';
  snapshot=await scopeInventory();
  assert.equal(snapshot.catalog.version,2);
  assert.equal(snapshot.catalog.scopes.find(s=>s.id==='alerts:write').available,false);
  assert.equal((await create({scopes:['alerts:write']})).status,409);
  role='owner';
  snapshot=await scopeInventory();
  assert.deepEqual(snapshot.catalog.scopes.filter(s=>s.available).map(s=>s.id),allScopes);
  assert.equal(snapshot.catalog.scopes.find(s=>s.id==='secrets:rotate').available,false);
  duplicateCatalog=true;
  assert.equal((await scopeInventory()).catalog.scoped_issuance_available,false);
  assert.equal((await create({scopes:['destinations:read']})).status,409);
  duplicateCatalog=false;
  response=await create({scopes:[...allScopes].reverse()});
  assert.equal(response.status,201);
  assert.deepEqual(writes.at(-1).scopes,allScopes);
  assert.deepEqual(await response.json(),{id,key:scopedKey});
  response=await post({key_action:'rotate',project_id:project,key_id:id});
  assert.equal(response.status,201);
  assert.deepEqual(await response.json(),{id:rotatedId,key:scopedKey});
  mismatch=true;
  response=await create({scopes:['destinations:read','usage:read']});
  assert.equal(response.status,503);
  assert.doesNotMatch(await response.text(),new RegExp(legacyKey));
  mismatch=false;
  catalogVersion=99;
  assert.equal((await scopeInventory()).catalog.scoped_issuance_available,false);
  assert.equal((await create({scopes:['usage:read']})).status,409);
  // Audited backend delete is a distinct POST, not ordinary revocation.
  const expiredId='55555555-5555-5555-5555-555555555555';
  keys=[{id,name:'Active fixture',is_active:true,revoked_at:null},
    {id:rotatedId,name:'Revoked fixture',is_active:false,revoked_at:'2026-01-01T00:00:00Z'},
    {id:expiredId,name:'Expired fixture',is_active:true,expires_at:'2026-01-01T00:00:00Z'}];
  const remove=(key_id, confirmation_name, project_id=project)=>post({key_action:'delete',key_id,confirmation_name,project_id});
  const before=writes.length;
  role='viewer';assert.equal((await remove(id,'Active fixture')).status,403);
  role='owner';assert.equal((await remove(id,'Wrong name')).status,400);
  assert.equal((await remove(account,'Unknown key')).status,404);
  assert.equal((await remove(id,'Active fixture',account)).status,404);
  assert.equal(writes.length,before);
  assert.equal((await scopeInventory()).remove,true);
  for(const key of [...keys]){
    const receipt=await remove(key.id,key.name);
    assert.equal(receipt.status,204);
    assert.equal(await receipt.text(),'');
    assert.deepEqual(writes.at(-1),{delete:key.id,body:{}});
    assert.equal((await scopeInventory()).keys.some(k=>k.id===key.id),false);
  }
  assert.equal((await scopeInventory()).keys.length,0);
  console.log('Scoped key adapter: v1/v2 exact catalog, thirteen permissions, tenant/role/receipt, rotation and audited-delete boundary.');
} finally { server.kill(); fixture.close(); }
