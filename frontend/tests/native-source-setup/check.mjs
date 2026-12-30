// Real Next adapter, hermetic backend; no external service requests.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { setTimeout as wait } from 'node:timers/promises';

const project = '11111111-1111-1111-1111-111111111111';
const account = '22222222-2222-2222-2222-222222222222';
const destination = '33333333-3333-3333-3333-333333333333';
const source = '44444444-4444-4444-4444-444444444444';
const route = '55555555-5555-5555-5555-555555555555';
const userToken = 'whrctl_fixture_test_only_session_token';
const secret = 'test-only-signing-secret';
const edgeOrigin = 'https://ingest.example.test';
let capability = ['checkout', 'sumsub', 'braintree', 'future_provider'];
let role = 'developer';
let customEnabled = false;
let standardDestinationEnabled = false;
let destinationWrites = [];
let standardSecret = 'whsec_' + Buffer.alloc(32,5).toString('base64');
let returnedDestinationProtocol = 'standard_webhooks';
let writes = [];
let brokenResponse = false;
const projectEndpoint = '/control/v2/projects/' + project + '/';
const endpoint = {id:destination,name:'Fixture receiver',url:'https://receiver.example.test',is_active:true};
const fixture = createServer(async (req, res) => {
  assert.equal(req.headers.authorization, 'Bearer ' + userToken);
  const url = new URL(req.url, 'http://127.0.0.1');
  const send = (status, data, headers = {}) => {
    res.writeHead(status, { 'Content-Type': 'application/json', ...headers }); res.end(JSON.stringify(data));
  };
  if (url.pathname === '/control/v2/projects/') {
    return url.searchParams.get('environment') === 'production'
      ? send(200, [{id:project,account_id:account,name:'Fixture',slug:'fixture',role,environment:'production',is_active:true}],{'X-Hookstride-Project-Environment':'v1:production'})
      : send(400, {environment:['Invalid']});
  }
  if (req.method === 'OPTIONS') return send(200, {}, {Allow:'GET, POST, OPTIONS'});
  if (url.pathname === projectEndpoint + 'incoming/sources/') {
    if (req.method !== 'POST') {
      const limit=Number(url.searchParams.get('limit')),offset=Number(url.searchParams.get('offset')??0);
      assert.ok(limit>=1&&limit<=100,'source setup must use bounded inventory');
      return send(200, {sources:[],count:0,limit,offset,ingest_path:'/ingest/v2/<source_id>/',native_setup_providers:capability,go_custom_enabled:customEnabled});
    }
    let raw = ''; for await (const chunk of req) raw += chunk;
    const data = JSON.parse(raw); writes.push(data);
    return send(201, {id:source,name:data.name,provider:data.provider,routing:'rules',is_active:true,
      runtime:'go',ingest_origin:edgeOrigin,signing_secret:secret,
      default_route:{id:route,source,endpoint:brokenResponse ? project : destination,event_pattern:'*',is_active:true}});
  }
  if (url.pathname === projectEndpoint + 'incoming/routes/') {
    const limit=Number(url.searchParams.get('limit')),offset=Number(url.searchParams.get('offset'));
    assert.equal(limit,100);return send(200,{routes:[],count:0,limit,offset});
  }
  if (url.pathname === projectEndpoint + 'destinations/') {
    if (req.method === 'POST') {
      let raw = ''; for await (const chunk of req) raw += chunk;
      const data = JSON.parse(raw); destinationWrites.push(data);
      return send(201,{destination:{...endpoint,signing_protocol:returnedDestinationProtocol},signing_secret:standardSecret});
    }
    return send(200, {results:[endpoint],count:1,next:null,previous:null}, standardDestinationEnabled ? {'X-Hookstride-Standard-Webhooks':'1'} : {});
  }
  if (url.pathname === projectEndpoint + 'destinations/' + destination + '/') return send(200, endpoint);
  return send(404, {});
});
const reserve = createServer().listen(0, '127.0.0.1');
fixture.listen(0, '127.0.0.1');
await Promise.all([once(reserve, 'listening'), once(fixture, 'listening')]);
const port = reserve.address().port;
reserve.close();
const origin = 'http://127.0.0.1:' + port;
const sessionKey = randomBytes(32).toString('hex');
const iv = randomBytes(12);
const cipher = createCipheriv('aes-256-gcm', createHash('sha256').update(sessionKey).digest(), iv);
const session = Buffer.concat([cipher.update(JSON.stringify({ version:1, token:userToken, expiresAt: Date.now() + 3600000 })),cipher.final()]);
const headers = { Origin: origin, Cookie: 'hookstride_web_session=' + Buffer.concat([iv,cipher.getAuthTag(),session]).toString('base64url'), 'Content-Type':'application/json' };
const server = spawn(process.execPath, ['node_modules/next/dist/bin/next','dev','--hostname','127.0.0.1','--port',String(port)], {
  env:{...process.env,NEXT_TELEMETRY_DISABLED:'1',HOOKSTRIDE_SESSION_SECRET:sessionKey,HOOKSTRIDE_BACKEND_ORIGIN:'http://127.0.0.1:'+fixture.address().port},
  stdio:'inherit',
});
try {
  for (let i = 0; ; i++) {
    if (i === 120 || server.exitCode !== null) throw Error('Next fixture did not start');
    if (await fetch(origin+'/login').then(r=>r.ok,()=>false)) break;
    await wait(250);
  }
  const url = origin+'/api/dashboard/live';
  const read = async () => {
    const response = await fetch(url+'?section=sources&project='+project,{headers});
    assert.equal(response.status,200);
    return await response.json();
  };
  const create = (provider, extra = {}) => fetch(url,{headers,method:'POST',body:JSON.stringify({
    ingress_action:'create_source',project_id:project,provider,name:'Native fixture',signing_secret:secret,default_destination:destination,...extra,
  })});
  assert.deepEqual((await read()).nativeSetupProviders,['checkout','sumsub']);
  assert.equal((await read()).customSetupAvailable,false);
  assert.equal((await create('custom',{signing_secret:undefined})).status,409);
  assert.equal((await create('custom',{signing_secret:undefined,default_destination:undefined})).status,400);
  assert.equal((await create('braintree')).status,400);
  assert.equal((await create('gitbucket')).status,409);
  assert.equal((await create('checkout',{ingest_origin:edgeOrigin})).status,400);
  assert.equal((await create('checkout',{default_destination:undefined})).status,400);
  assert.equal((await create('sumsub',{signing_secret:undefined})).status,400);
  assert.equal((await create('sumsub',{default_destination:account})).status,404);
  assert.equal(writes.length,0);
  for (const slug of ['checkout','sumsub']) {
    const response = await create(slug);
    assert.equal(response.status,201);
    assert.equal((await response.json()).source.ingest_url,edgeOrigin+'/ingest/v2/'+source+'/');
    assert.equal(JSON.stringify(await read()).includes(secret),false);
    assert.deepEqual(writes.at(-1),{name:'Native fixture',provider:slug,routing:'rules',signing_secret:secret,default_destination:destination});
  }
  customEnabled = true;
  assert.equal((await read()).customSetupAvailable,true);
  assert.equal((await create('custom')).status,400);
  assert.equal((await create('custom',{signing_secret:undefined,default_destination:account})).status,404);
  const custom = await create('custom',{signing_secret:undefined});
  assert.equal(custom.status,201);
  assert.equal((await custom.json()).signing_secret,secret);
  assert.deepEqual(writes.at(-1),{name:'Native fixture',provider:'custom',routing:'rules',default_destination:destination});
  assert.doesNotMatch(JSON.stringify(await read()),/test-only-signing-secret|signing_secret/);
  brokenResponse = true;
  assert.equal((await create('custom',{signing_secret:undefined})).status,503);
  brokenResponse = false;
  const redacted = await create('checkout');
  assert.doesNotMatch(await redacted.text(),/test-only-signing-secret|signing_secret/);
  capability = ['checkout', {bad:'field'}];
  assert.deepEqual((await read()).nativeSetupProviders,[]);
  assert.equal((await create('checkout')).status,409);
  capability = ['gitbucket'];
  assert.deepEqual((await read()).nativeSetupProviders,['gitbucket']);
  const writesBeforeUnsupported = writes.length;
  assert.equal((await create('medusa_cloud')).status,409);
  assert.equal(writes.length,writesBeforeUnsupported);
  capability = ['gitbucket','medusa_cloud'];
  assert.deepEqual((await read()).nativeSetupProviders,['gitbucket','medusa_cloud']);
  assert.equal((await create('medusa_cloud')).status,201);
  assert.equal((await create('standard_webhooks',{signing_secret:standardSecret})).status,409);
  capability = ['standard_webhooks','future_provider'];
  assert.deepEqual((await read()).nativeSetupProviders,['standard_webhooks']);
  assert.equal((await create('standard_webhooks')).status,400);
  const inbound = await create('standard_webhooks',{signing_secret:standardSecret});
  assert.equal(inbound.status,201);
  assert.equal((await inbound.json()).source.provider,'standard_webhooks');
  assert.equal(writes.at(-1).signing_secret,standardSecret);
  assert.equal(JSON.stringify(await read()).includes(standardSecret),false);
  const getDestinations = async () => {
    const r = await fetch(url+'?section=destinations&project='+project,{headers});
    assert.equal(r.status,200); return await r.json();
  };
  const createDestination = (patch = {}) => fetch(url,{headers,method:'POST',body:JSON.stringify({
    destination_action:'create',project_id:project,name:'Standard receiver',url:'https://receiver.example.test',
    signing_protocol:'standard_webhooks',...patch,
  })});
  assert.equal((await getDestinations()).capabilities.standardWebhooks,false);
  assert.equal((await createDestination()).status,409);
  assert.equal(destinationWrites.length,0);
  standardDestinationEnabled = true;
  assert.equal((await getDestinations()).capabilities.standardWebhooks,true);
  assert.equal((await createDestination({signing_protocol:'unknown'})).status,400);
  assert.equal((await createDestination({project_id:account})).status,404);
  const outbound = await createDestination();
  assert.equal(outbound.status,201);
  const creation = await outbound.json();
  assert.equal(creation.destination.signing_protocol,'standard_webhooks');
  assert.equal(creation.signing_secret,standardSecret);
  assert.equal(destinationWrites.at(-1).signing_protocol,'standard_webhooks');
  assert.equal(JSON.stringify(await getDestinations()).includes(standardSecret),false);
  returnedDestinationProtocol = 'hookstride_hmac';
  assert.equal((await createDestination()).status,503);
  returnedDestinationProtocol = 'standard_webhooks';
  role = 'viewer';
  assert.equal((await getDestinations()).capabilities.standardWebhooks,false);
  assert.equal((await createDestination()).status,403);
  assert.deepEqual((await read()).nativeSetupProviders,[]);
  assert.equal((await read()).customSetupAvailable,false);
  assert.equal((await create('custom',{signing_secret:undefined})).status,403);
  assert.equal((await create('medusa_cloud')).status,403);
  role = 'owner';
  capability = ['gitbucket'];
  brokenResponse = true;
  assert.equal((await create('gitbucket')).status,503);
  console.log('Native source inventory and mutation: exact providers, project scope, required route, callback integrity, permissions and redaction passed.');
} finally {
  server.kill();
  fixture.close();
}
