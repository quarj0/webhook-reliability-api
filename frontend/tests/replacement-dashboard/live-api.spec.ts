import { test, expect } from '@playwright/test';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';

test('live adapter rejects unauthenticated inventory and project reads', async ({ request }) => {
  for (const path of ['/api/dashboard/live', '/api/dashboard/live?section=overview&project=11111111-1111-1111-1111-111111111111']) {
    const response = await request.get(path);
    expect(response.status()).toBe(401);
    expect(response.headers()['cache-control']).toContain('no-store');
  }
});

const workspaceId = '22222222-2222-2222-2222-222222222222';
const projectId = '11111111-1111-1111-1111-111111111111';
function fixtureCookie() {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789';
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', createHash('sha256').update(secret).digest(), iv);
  const payload = JSON.stringify({version:1,token:'whrctl_fixture_not_a_real_token',expiresAt:Date.now()+60_000*30});
  const encrypted = Buffer.concat([cipher.update(payload, 'utf8'), cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString('base64url');
}

test('signed-in dashboard uses real inventory without writing Production data to browser preview storage', async ({ page, context }) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  let deleted = false;
  let failDelete = true;
  const writes: unknown[] = [];
  await page.route('**/api/dashboard/live**', async route => {
    const req = route.request();
    const url = new URL(req.url());
    if (req.method() === 'DELETE') {
      writes.push(req.postDataJSON());
      if (failDelete) return route.fulfill({status:503,json:{detail:'Backend request failed.'}});
      deleted = true;
      return route.fulfill({status:204,body:''});
    }
    if (url.searchParams.has('section')) return route.fulfill({json:{usage:{allowance:{effective_plan:'free',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{
      user:{id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},
      capabilities:{create:true,deletion:true},
      memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner',can_create_project:true}],
      projects:deleted?[]:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}],
    }});
  });
  await page.goto('/dashboard');
  await expect(page.locator('aside').getByRole('button',{name:'Production',exact:true})).toBeVisible();
  await page.locator('nav').getByRole('button',{name:/^Projects/}).click();
  await expect(page.getByRole('heading',{name:'Backend Project',exact:true})).toBeVisible();
  const stored = await page.evaluate(()=>Object.keys(localStorage).filter(k=>k.startsWith('hookstride.dashboard.preview.v2:Production:')));
  expect(stored).toEqual([]);
  await page.getByTitle('Delete Backend Project').click();
  await page.getByPlaceholder('Backend Project').fill('Backend Project');
  await page.getByRole('button',{name:'Delete Project',exact:true}).click();
  await expect(page.getByText('Project deletion failed')).toBeVisible();
  await expect(page.getByRole('heading',{name:'Backend Project',exact:true})).toBeVisible();
  failDelete = false;
  await page.getByRole('button',{name:'Delete Project',exact:true}).click();
  await expect(page.getByRole('heading',{name:'No projects created in this workspace'})).toBeVisible();
  expect(writes).toEqual([{project_id:projectId,confirmation_name:'Backend Project'},{project_id:projectId,confirmation_name:'Backend Project'}]);
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Backend Project',exact:true})).toHaveCount(0);
});

test('live standard key lifecycle uses backend responses and never stores the secret', async ({page,context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const keyId='33333333-3333-3333-3333-333333333333';
  const rotatedId='44444444-4444-4444-4444-444444444444';
  const issuedSecret='fixture-secret-not-a-real-credential';
  const rotatedSecret='fixture-rotated-not-a-real-credential';
  const writes: unknown[]=[];
  let keys: Record<string,unknown>[]=[];
  let failCreate=true;
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request();
    const url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON();
      writes.push(body);
      if(body.key_action==='create'){
        if(failCreate) return route.fulfill({status:503,json:{detail:'Backend request failed.'}});
        keys=[{id:keyId,name:'Fixture key',masked_key:'whr_…1234',scopes:null,is_active:true,expires_at:'2099-01-01T00:00:00Z',revoked_at:null}];
        return route.fulfill({status:201,json:{id:keyId,key:issuedSecret}});
      }
      if(body.key_action==='rotate'){
        keys=[{...keys[0],id:rotatedId,masked_key:'whr_…5678'}];
        return route.fulfill({status:201,json:{id:rotatedId,key:rotatedSecret}});
      }
      keys=keys.map(k=>({...k,is_active:false,revoked_at:'2026-12-16T00:00:00Z'}));
      return route.fulfill({status:204,body:''});
    }
    if(url.searchParams.get('section')==='security') return route.fulfill({json:{keys,canManage:true,create:true,catalog:{scopes:[{id:'events:write',description:'Send events',available:false}]}}});
    if(url.searchParams.has('section')) return route.fulfill({json:{usage:{allowance:{effective_plan:'free',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/API Keys/}).click();
  await page.getByRole('button',{name:'Create API Key',exact:true}).click();
  await page.getByLabel('Key Name').fill('Fixture key');
  await expect(page.getByText('This key has standard project permissions.',{exact:false})).toBeVisible();
  await page.getByRole('button',{name:'Generate Secret Key'}).click();
  await expect(page.getByRole('alert').filter({hasText:'Backend request failed.'})).toBeVisible();
  await expect(page.getByTestId('one-time-api-key')).toHaveCount(0);
  failCreate=false;
  await page.getByRole('button',{name:'Generate Secret Key'}).click();
  await expect(page.getByTestId('one-time-api-key')).toHaveText(issuedSecret);
  await page.getByRole('button',{name:'Dismiss secret banner'}).click();
  await expect(page.getByTestId('one-time-api-key')).toHaveCount(0);
  await page.getByRole('button',{name:'Rotate',exact:true}).click();
  await page.getByRole('button',{name:'Confirm Rotation'}).click();
  await expect(page.getByTestId('one-time-api-key')).toHaveText(rotatedSecret);
  await page.getByRole('button',{name:'Dismiss secret banner'}).click();
  await page.getByRole('button',{name:'Revoke',exact:true}).click();
  await page.getByRole('button',{name:'Confirm Revocation'}).click();
  await expect(page.getByText('Revoked',{exact:true})).toBeVisible();
  expect(writes).toEqual([{key_action:'create',project_id:projectId,name:'Fixture key',expires_days:90},{key_action:'create',project_id:projectId,name:'Fixture key',expires_days:90},{key_action:'rotate',project_id:projectId,key_id:keyId},{key_action:'revoke',project_id:projectId,key_id:rotatedId}]);
  const stored=await page.evaluate(()=>JSON.stringify(localStorage));
  expect(stored).not.toContain(issuedSecret);
  expect(stored).not.toContain(rotatedSecret);
});

test('live destination controls persist only accepted backend changes and display one-time secrets', async ({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const destinationId='55555555-5555-5555-5555-555555555555';
  const secret='fixture-signing-secret-not-real';
  const rotated='fixture-rotated-signing-secret-not-real';
  let items: Record<string,unknown>[]=[];
  let protectedDelete=true;
  const writes: Record<string,unknown>[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request();
    const url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON();
      writes.push(body);
      switch(body.destination_action){
        case 'create':
          items=[{id:destinationId,name:body.name,url:body.url,is_active:true,auto_replay_available:true,auto_replay_enabled:false}];
          return route.fulfill({status:201,json:{destination:items[0],signing_secret:secret}});
        case 'edit':
          items=[{...items[0],name:body.name,url:body.url}];
          return route.fulfill({json:{destination:items[0]}});
        case 'status':
          items=[{...items[0],is_active:body.is_active}];
          return route.fulfill({json:{destination:items[0]}});
        case 'auto_replay':
          items=[{...items[0],auto_replay_enabled:body.auto_replay_enabled}];
          return route.fulfill({json:{destination:items[0]}});
        case 'rotate':
          return route.fulfill({json:{id:destinationId,signing_secret:rotated}});
        case 'delete':
          if(protectedDelete)return route.fulfill({status:409,json:{detail:'Pause it instead to preserve history.'}});
          items=[];
          return route.fulfill({status:204,body:''});
      }
      return route.fulfill({status:400,json:{detail:'Unknown action'}});
    }
    if(url.searchParams.get('section')==='destinations')return route.fulfill({json:{results:items,count:items.length,page:1,hasNext:false,hasPrevious:false,capabilities:{create:true,edit:true,remove:true,rotate:true}}});
    if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/Destinations/}).click();
  await page.getByRole('button',{name:'Register Destination',exact:true}).click();
  const dialog=page.getByRole('dialog');
  await dialog.getByLabel('Destination Name').fill('Live Receiver');
  await dialog.getByLabel('Receiver URL').fill('https://receiver.example.invalid/webhook');
  await dialog.getByRole('button',{name:'Register Destination',exact:true}).click();
  await expect(page.getByTestId('one-time-destination-secret')).toHaveText(secret);
  await page.getByRole('button',{name:'Dismiss signing secret'}).click();
  await expect(page.getByRole('heading',{name:'Live Receiver',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Pause',exact:true}).click();
  await expect(page.getByRole('button',{name:'Resume',exact:true})).toBeEnabled();
  await page.getByRole('button',{name:'Resume',exact:true}).click();
  await expect(page.getByRole('button',{name:'Pause',exact:true})).toBeEnabled();
  await page.getByRole('button',{name:'Auto-Replay: Off',exact:true}).click();
  await expect(page.getByRole('button',{name:'Auto-Replay: Enabled',exact:true})).toBeEnabled();
  await page.getByRole('button',{name:'Edit destination Live Receiver'}).click();
  await dialog.getByLabel('Destination Name').fill('Renamed Receiver');
  await dialog.getByRole('button',{name:'Save Destination'}).click();
  await expect(page.getByRole('heading',{name:'Renamed Receiver',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Rotate Signing Secret',exact:true}).click();
  await dialog.getByRole('button',{name:'Confirm Rotation'}).click();
  await expect(page.getByTestId('one-time-destination-secret')).toHaveText(rotated);
  await page.getByRole('button',{name:'Dismiss signing secret'}).click();
  await page.getByRole('button',{name:'Delete destination Renamed Receiver'}).click();
  await dialog.getByLabel('Confirm destination name').fill('Renamed Receiver');
  await dialog.getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(dialog.getByRole('alert')).toContainText('Pause it instead');
  await expect(page.getByRole('heading',{name:'Renamed Receiver',exact:true})).toBeVisible();
  protectedDelete=false;
  await dialog.getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(page.getByRole('heading',{name:'No outbound destinations yet'})).toBeVisible();
  expect(writes.map(x=>x.destination_action)).toEqual(['create','status','status','auto_replay','edit','rotate','delete','delete']);
  expect(writes.every(x=>x.project_id===projectId)).toBe(true);
  const stored=await page.evaluate(()=>JSON.stringify(localStorage));
  expect(stored).not.toContain(secret);
  expect(stored).not.toContain(rotated);
});

test('live inbound source and routing use authoritative inventory and one-time custom secrets',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const sourceId='66666666-6666-6666-6666-666666666666';
  const destinationId='77777777-7777-7777-7777-777777777777';
  const routeId='88888888-8888-8888-8888-888888888888';
  const secret='fixture-source-signing-secret-not-real';
  let sources:Record<string,unknown>[]=[];
  let routes:Record<string,unknown>[]=[];
  let failRoute=true;
  const writes:Record<string,unknown>[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON();writes.push(body);
      if(body.ingress_action==='create_source'){
        sources=[{id:sourceId,name:body.name,provider:'custom',routing:'rules',is_active:true,advanced_conditions:true,ingest_url:'https://api.example.invalid/ingest/v2/'+sourceId+'/'}];
        return route.fulfill({status:201,json:{source:sources[0],signing_secret:secret}});
      }
      if(body.ingress_action==='create_route'||body.ingress_action==='create_condition_route'){
        if(failRoute)return route.fulfill({status:409,json:{detail:'Backend request failed.'}});
        routes=[...routes,{id:routeId,source:sourceId,endpoint:destinationId,event_pattern:body.event_pattern,is_active:true,conditions:body.conditions??{}}];
        return route.fulfill({status:201,json:{id:routeId}});
      }
      return route.fulfill({status:400,json:{detail:'Unsupported operation'}});
    }
    if(['sources','routing'].includes(url.searchParams.get('section')??''))return route.fulfill({json:{
      sources,routes,destinations:[{id:destinationId,name:'Receiver',is_active:true,url:'https://receiver.example.invalid'}],
      destinationPage:1,hasNext:false,hasPrevious:false,shopifyAvailable:false,
      capabilities:{createSource:true,createRoute:true,createConditions:true,updateSecret:true}}});
    if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/Inbound Sources/}).click();
  await page.getByRole('button',{name:'New Source',exact:true}).click();
  const dialog=page.getByRole('dialog');
  await dialog.getByLabel('Source Name').fill('Custom Source');
  await expect(dialog.locator('option[value="shopify"][disabled]')).toHaveCount(1);
  await expect(dialog.locator('option[value="resend"]')).toHaveCount(0);
  await dialog.getByRole('button',{name:'Create Source'}).click();
  await expect(page.getByTestId('one-time-source-secret')).toHaveText(secret);
  await page.getByRole('button',{name:'Dismiss source secret'}).click();
  await expect(page.getByRole('heading',{name:'Custom Source',exact:true})).toBeVisible();
  await page.locator('nav').getByRole('button',{name:/Routing & Transforms/}).click();
  await page.getByRole('button',{name:'Add Conditional Route'}).click();
  await dialog.getByLabel('Destination',{exact:true}).selectOption(destinationId);
  await dialog.getByLabel('Event Filter').fill('payment.*');
  await dialog.getByRole('button',{name:'Save Connection'}).click();
  await expect(dialog.getByRole('alert')).toContainText('Backend request failed.');
  await expect(page.getByText('No connections configured.')).toBeVisible();
  failRoute=false;
  await dialog.getByRole('button',{name:'Save Connection'}).click();
  await expect(page.getByRole('cell',{name:'payment.*',exact:true})).toBeVisible();
  expect(writes.map(w=>w.ingress_action)).toEqual(['create_source','create_condition_route','create_condition_route']);
  expect(writes.every(w=>w.project_id===projectId)).toBe(true);
  expect(writes[0]).not.toHaveProperty('signing_secret');
  expect(writes[2].conditions).toEqual({mode:'all',rules:[{path:'data.currency',op:'eq',value:'USD'}]});
  expect(await page.evaluate(()=>JSON.stringify(localStorage))).not.toContain(secret);
});

test('delivery contract uses backend preview and saves payload format without changing receiver auth',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const destinationId='55555555-5555-5555-5555-555555555555';
  let contract={endpoint:destinationId,payload_format:'envelope',field_map:{},field_map_json:'{}',auth_mode:'bearer',credential_configured:true};
  let rejectSave=true;
  const writes:Record<string,unknown>[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON();writes.push(body);
      if(body.contract_action==='preview')return route.fulfill({json:{body:'{"order_id":"sample-123"}',bytes:25,payload_format:'mapped'}});
      if(rejectSave)return route.fulfill({status:403,json:{detail:'This operation is unavailable for your current plan or role.'}});
      contract={...contract,payload_format:body.payload_format,field_map:JSON.parse(body.field_map_json),field_map_json:body.field_map_json};
      return route.fulfill({json:{contract}});
    }
    if(url.searchParams.get('section')==='delivery-contract')return route.fulfill({json:{contract,canSave:true,canPreview:true}});
    if(url.searchParams.get('section')==='destinations')return route.fulfill({json:{results:[{id:destinationId,name:'Receiver',url:'https://receiver.example.invalid',is_active:true,auto_replay_available:false,auto_replay_enabled:false}],count:1,page:1,hasNext:false,hasPrevious:false,capabilities:{create:true,edit:true,remove:true,rotate:true}}});
    if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/Destinations/}).click();
  await page.getByRole('button',{name:'Configure delivery for Receiver'}).click();
  const dialog=page.getByRole('dialog',{name:'Delivery Format'});
  await dialog.getByLabel('Payload Format').selectOption('mapped');
  await dialog.getByLabel('Field Map JSON').fill('{"order_id":{"const":9007199254740993}}');
  await dialog.getByLabel('Sample Payload').fill('{"order":{"id":9007199254740993}}');
  await dialog.getByRole('button',{name:'Preview Payload'}).click();
  await expect(dialog.getByTestId('delivery-preview')).toHaveText('{"order_id":"sample-123"}');
  await dialog.getByRole('button',{name:'Save Delivery Format'}).click();
  await expect(dialog.getByRole('alert')).toContainText('unavailable for your current plan');
  expect(contract.payload_format).toBe('envelope');
  rejectSave=false;
  await dialog.getByRole('button',{name:'Save Delivery Format'}).click();
  await expect(dialog.getByText('Delivery format saved.')).toBeVisible();
  expect(contract.payload_format).toBe('mapped');
  expect(contract.auth_mode).toBe('bearer');
  expect(writes.map(w=>w.contract_action)).toEqual(['preview','save','save']);
  expect(writes[0].payload_json).toContain('9007199254740993');
  expect(writes[2].field_map_json).toContain('9007199254740993');
  expect(writes.every(w=>!('auth_mode' in w)&&!('credential' in w)&&w.project_id===projectId&&w.destination_id===destinationId)).toBe(true);
  await dialog.getByRole('button',{name:'Close',exact:true}).click();
  await page.getByRole('button',{name:'Configure delivery for Receiver'}).click();
  await expect(dialog.getByLabel('Payload Format')).toHaveValue('mapped');
});

test('delivery inspector filters and paginates authoritative history and inspects redacted attempts',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const eventId='99999999-9999-9999-9999-999999999999';
  const event={id:eventId,event_type:'payment.succeeded',destination_name:'Receiver',status:'failed',attempt_count:2,origin:'incoming',created_at:'2026-12-16T12:00:00Z'};
  const queries:URLSearchParams[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(url.searchParams.get('section')==='logs'){
      queries.push(url.searchParams);
      return route.fulfill({json:{results:[event],count:26,page:Number(url.searchParams.get('page')??1),hasNext:url.searchParams.get('page')!=='2',hasPrevious:url.searchParams.get('page')==='2'}});
    }
    if(url.searchParams.get('section')==='event-detail')return route.fulfill({json:{event,payload_json:'{"order_id":9007199254740993,"token":"[redacted]"}',attempts:[{attempt_number:2,status_code:503,duration_ms:42,error:'Receiver unavailable',request_headers:{authorization:'[redacted]'}}]}});
    if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/Delivery Inspector/}).click();
  await page.getByLabel('Search deliveries').fill('payment');
  await page.getByLabel('Delivery status').selectOption('failed');
  await page.getByRole('button',{name:'Apply Filters'}).click();
  await expect.poll(()=>queries.some(q=>q.get('q')==='payment'&&q.get('status')==='failed')).toBe(true);
  await page.getByRole('button',{name:'Next',exact:true}).click();
  await expect(page.getByText('Page 2 · 26 deliveries')).toBeVisible();
  expect(queries.at(-1)?.get('status')).toBe('failed');
  await page.getByRole('button',{name:/payment.succeeded/}).click();
  const dialog=page.getByRole('dialog',{name:'Delivery Details'});
  await expect(dialog.getByTestId('event-payload')).toContainText('9007199254740993');
  await dialog.getByText('Attempt 2 · HTTP 503 · 42 ms').click();
  await expect(dialog.getByText('Error: Receiver unavailable')).toBeVisible();
  await expect(dialog.getByText('Replay is not connected here:',{exact:false})).toBeVisible();
  await dialog.getByRole('button',{name:'Close delivery details'}).click();
  await expect(dialog).toHaveCount(0);
});

test('live API key edit preserves permissions and deletion requires confirmation',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const id='33333333-3333-3333-3333-333333333333';
  let keys:Record<string,unknown>[]=[{id,name:'Receiver key',masked_key:'whr_…1234',scopes:null,is_active:true,expires_at:'2099-01-01T00:00:00Z',revoked_at:null}];
  const writes:Record<string,unknown>[]=[];let rejectDelete=true;
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON();writes.push(body);
      if(body.key_action==='edit'){keys=[{...keys[0],name:body.name}];return route.fulfill({json:{id}});}
      if(body.key_action==='delete'){
        if(rejectDelete)return route.fulfill({status:409,json:{detail:'Backend request failed.'}});
        keys=[];return route.fulfill({status:204,body:''});
      }
      return route.fulfill({status:400,json:{detail:'Unsupported action'}});
    }
    if(url.searchParams.get('section')==='security')return route.fulfill({json:{keys,canManage:true,create:true,edit:true,remove:true,catalog:{scopes:[]}}});
    if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/API Keys/}).click();
  await page.getByRole('button',{name:'Edit',exact:true}).click();
  const edit=page.getByRole('dialog',{name:'Edit API key'});
  await edit.getByLabel('Key Name').fill('Renamed key');
  await edit.getByRole('button',{name:'Save Key'}).click();
  await expect(page.getByText('Renamed key',{exact:true})).toBeVisible();
  expect(writes[0]).toEqual({key_action:'edit',project_id:projectId,key_id:id,name:'Renamed key'});
  await page.getByRole('button',{name:'Delete',exact:true}).click();
  const del=page.getByRole('dialog',{name:'Delete API key'});
  await expect(del.getByRole('button',{name:'Confirm Deletion'})).toBeDisabled();
  await del.getByLabel('Confirm key name').fill('Renamed key');
  await del.getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(del.getByRole('alert')).toContainText('Backend request failed.');
  rejectDelete=false;
  await del.getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(page.getByText('No API keys in this environment yet.')).toBeVisible();
  expect(writes[2]).toEqual({key_action:'delete',project_id:projectId,key_id:id,confirmation_name:'Renamed key'});
  await expect(page.getByTestId('one-time-api-key')).toHaveCount(0);
});

test('reference routing persists bindings and issues and revokes one-time registration keys',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const sourceId='66666666-6666-6666-6666-666666666666',destinationId='77777777-7777-7777-7777-777777777777';
  const bindingId='88888888-8888-8888-8888-888888888888',keyId='33333333-3333-3333-3333-333333333333';
  const source={id:sourceId,name:'Reference source',provider:'stripe',routing:'reference',is_active:true,reference_path:'data.customer'};
  const destination={id:destinationId,name:'Receiver',is_active:true,url:'https://receiver.example.invalid'};
  const secret='fixture-registration-key-not-real';
  let bindings:Record<string,unknown>[]=[];let keys:Record<string,unknown>[]=[];let conflict=true;
  const writes:Record<string,unknown>[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON();writes.push(body);
      if(body.reference_action==='bind'){
        if(conflict)return route.fulfill({status:409,json:{detail:'Reference already assigned.'}});
        bindings=[{id:bindingId,source:sourceId,endpoint:destinationId,reference:body.reference}];
        return route.fulfill({status:201,json:{id:bindingId,created:true}});
      }
      if(body.reference_action==='issue'){
        keys=[{id:keyId,source:sourceId,endpoint:destinationId,name:body.name,masked_key:'reg_…1234',expires_at:'2099-01-01T00:00:00Z',is_active:true}];
        return route.fulfill({status:201,json:{id:keyId,key:secret}});
      }
      if(body.reference_action==='revoke'){keys=keys.map(k=>({...k,is_active:false}));return route.fulfill({json:{revoked:true}});}
      return route.fulfill({status:400,json:{detail:'Unsupported action'}});
    }
    if(url.searchParams.get('section')==='reference-routing')return route.fulfill({json:{sources:[source],destinations:[destination],bindings,keys,page:1,hasNext:false,hasPrevious:false,capabilities:{createBinding:true,createKey:true,revoke:true}}});
    if(url.searchParams.get('section')==='routing')return route.fulfill({json:{sources:[source],routes:[],destinations:[destination],destinationPage:1,hasNext:false,hasPrevious:false,capabilities:{createRoute:true,createConditions:true}}});
    if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/Routing & Transforms/}).click();
  await page.getByRole('button',{name:'Add Binding'}).click();
  const binding=page.getByRole('dialog',{name:'Add Reference Binding'});
  await binding.getByLabel('Binding Destination').selectOption(destinationId);
  await binding.getByLabel('Reference',{exact:true}).fill('customer-123');
  await binding.getByRole('button',{name:'Save Binding'}).click();
  await expect(binding.getByRole('alert')).toContainText('Reference already assigned.');
  conflict=false;
  await binding.getByRole('button',{name:'Save Binding'}).click();
  await expect(page.getByRole('cell',{name:'customer-123',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Issue Registration Key'}).click();
  const issue=page.getByRole('dialog',{name:'Issue Registration Key'});
  await issue.getByLabel('Binding Destination').selectOption(destinationId);
  await issue.getByLabel('Registration Key Name').fill('Customer registration');
  await issue.getByRole('button',{name:'Generate Registration Key'}).click();
  await expect(page.getByTestId('one-time-registration-key')).toHaveText(secret);
  await page.getByRole('button',{name:'Dismiss registration key'}).click();
  await page.getByRole('button',{name:'Revoke Key',exact:true}).click();
  const revoke=page.getByRole('dialog',{name:'Revoke Registration Key'});
  await expect(revoke.getByRole('button',{name:'Confirm Revocation'})).toBeDisabled();
  await revoke.getByLabel('Confirm registration key name').fill('Customer registration');
  await revoke.getByRole('button',{name:'Confirm Revocation'}).click();
  await expect(page.getByRole('cell',{name:'Revoked',exact:true})).toBeVisible();
  expect(writes.map(x=>x.reference_action)).toEqual(['bind','bind','issue','revoke']);
  expect(writes.every(x=>x.project_id===projectId)).toBe(true);
  expect(await page.evaluate(()=>JSON.stringify(localStorage))).not.toContain(secret);
});

test('workspace team operations use real membership inventory, permissions and confirmation',async({page,context})=>{
 await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
 const memberId='33333333-3333-3333-3333-333333333333',inviteId='44444444-4444-4444-4444-444444444444';
 let name='Fixture Workspace';
 let members=[{id:'55555555-5555-5555-5555-555555555555',email:'fixture@example.invalid',role:'owner',is_self:true},{id:memberId,email:'member@example.invalid',role:'developer',is_self:false}];
 let invitations:Record<string,unknown>[]=[];
 let denyRemove=true;const writes:Record<string,unknown>[]=[];
 await page.route('**/api/dashboard/live**',async route=>{
  const req=route.request(),url=new URL(req.url());
  if(req.method()==='POST'){
   const body=req.postDataJSON();writes.push(body);
   switch(body.workspace_action){
    case 'rename':name=body.name;return route.fulfill({json:{updated:true}});
    case 'invite':invitations=[{id:inviteId,email:body.email,role:body.role,expires_at:'2099-01-01T00:00:00Z'}];return route.fulfill({status:201,json:{sent:true,id:inviteId}});
    case 'role':members=members.map(m=>m.id===memberId?{...m,role:body.role}:m);return route.fulfill({json:{updated:true}});
    case 'remove':if(denyRemove)return route.fulfill({status:409,json:{detail:'Backend request failed.'}});members=members.filter(m=>m.id!==memberId);return route.fulfill({json:{updated:true}});
    case 'resend':return route.fulfill({status:201,json:{sent:true,id:inviteId}});
    case 'revoke':invitations=[];return route.fulfill({json:{revoked:true}});
   }
   return route.fulfill({status:400,json:{detail:'Unsupported action'}});
  }
  if(url.searchParams.get('section')==='workspace')return route.fulfill({json:{workspace:{id:workspaceId,name,role:'owner',project_allowance:{can_create:true}},teamStatus:'available',team:{can_invite:true,members,invitations},capabilities:{rename:true,invite:true,manageMember:true,resend:true,revoke:true}}});
  if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
  return route.fulfill({json:{user:{id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:name,role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:name,name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
 });
 await page.goto('/dashboard');
 await page.locator('nav').getByRole('button',{name:/Workspace & Team/}).click();
 await page.getByRole('button',{name:'Rename Workspace'}).click();
 const rename=page.getByRole('dialog',{name:'Rename Workspace'});
 await rename.getByLabel('Workspace Name').fill('Renamed workspace');
 await rename.getByRole('button',{name:'Save Workspace'}).click();
 await expect(page.getByRole('heading',{name:'Renamed workspace',exact:true})).toBeVisible();
 const owner=page.getByRole('row').filter({hasText:'fixture@example.invalid'});
 await expect(owner.getByRole('button',{name:'Change Role'})).toBeDisabled();
 const member=page.getByRole('row').filter({hasText:'member@example.invalid'});
 await member.getByRole('button',{name:'Change Role'}).click();
 const role=page.getByRole('dialog',{name:'Change Member Role'});
 await role.getByLabel('Role',{exact:true}).selectOption('viewer');
 await role.getByRole('button',{name:'Save Role'}).click();
 await expect(member.getByRole('cell',{name:'viewer',exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Invite Member'}).click();
 const invite=page.getByRole('dialog',{name:'Invite Member'});
 await invite.getByLabel('Email',{exact:true}).fill('invite@example.invalid');
 await invite.getByRole('button',{name:'Send Invitation'}).click();
 const pending=page.getByRole('row').filter({hasText:'invite@example.invalid'});
 await pending.getByRole('button',{name:'Resend',exact:true}).click();
 await page.getByRole('button',{name:'Confirm Resend'}).click();
 await expect(page.getByText('Invitation sent.',{exact:true})).toBeVisible();
 await pending.getByRole('button',{name:'Revoke',exact:true}).click();
 const revoke=page.getByRole('dialog',{name:'Revoke Invitation'});
 await expect(revoke.getByRole('button',{name:'Confirm Revocation'})).toBeDisabled();
 await revoke.getByLabel('Confirm email').fill('invite@example.invalid');
 await revoke.getByRole('button',{name:'Confirm Revocation'}).click();
 await expect(page.getByText('No pending invitations.',{exact:true})).toBeVisible();
 await member.getByRole('button',{name:'Remove',exact:true}).click();
 const remove=page.getByRole('dialog',{name:'Remove Member'});
 await remove.getByLabel('Confirm email').fill('member@example.invalid');
 await remove.getByRole('button',{name:'Confirm Removal'}).click();
 await expect(remove.getByRole('alert')).toContainText('Backend request failed.');
 denyRemove=false;
 await remove.getByRole('button',{name:'Confirm Removal'}).click();
 await expect(member).toHaveCount(0);
 expect(writes.map(w=>w.workspace_action)).toEqual(['rename','role','invite','resend','revoke','remove','remove']);
 expect(writes.every(w=>w.account_id===workspaceId)).toBe(true);
});

test('workspace retirement and recreation are authoritative and retry-safe',async({page,context})=>{
 await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
 let name='Fixture Workspace',exists=true,denyDelete=true,failCreate=true;
 const writes:Record<string,unknown>[]=[];
 await page.route('**/api/dashboard/live**',async route=>{
  const req=route.request(),url=new URL(req.url());
  if(req.method()==='POST'){
   const body=req.postDataJSON();writes.push(body);
   if(body.workspace_action==='delete'){
    if(denyDelete)return route.fulfill({status:409,json:{detail:'Resolve pending payments first.'}});
    exists=false;return route.fulfill({status:204,body:''});
   }
   if(body.workspace_action==='create'){
    if(failCreate)return route.fulfill({status:503,json:{detail:'Backend request failed.'}});
    exists=true;name=body.name;return route.fulfill({status:201,json:{account_id:workspaceId,project_id:projectId}});
   }
   return route.fulfill({status:400,json:{detail:'Unsupported action'}});
  }
  if(url.searchParams.get('section')==='workspace')return route.fulfill({json:{workspace:{id:workspaceId,name,role:'owner',project_allowance:{can_create:true}},teamStatus:'available',team:{can_invite:false,members:[],invitations:[]},capabilities:{rename:true,removeWorkspace:true}}});
  if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'free',events_remaining:37}},metrics:null}});
  return route.fulfill({json:{user:{id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true,workspaceCreate:!exists},memberships:exists?[{account_id:workspaceId,account_name:name,role:'owner'}]:[],projects:exists?[{id:projectId,account_id:workspaceId,account_name:name,name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]:[]}});
 });
 await page.goto('/dashboard');
 await page.locator('nav').getByRole('button',{name:/Workspace & Team/}).click();
 await page.getByRole('button',{name:'Delete Workspace',exact:true}).click();
 const deletion=page.getByRole('dialog',{name:'Delete Workspace'});
 await expect(deletion.getByRole('button',{name:'Confirm Workspace Deletion'})).toBeDisabled();
 await deletion.getByLabel('Confirm workspace name').fill('Fixture Workspace');
 await deletion.getByRole('button',{name:'Confirm Workspace Deletion'}).click();
 await expect(deletion.getByRole('alert')).toContainText('Resolve pending payments first.');
 denyDelete=false;
 await deletion.getByRole('button',{name:'Confirm Workspace Deletion'}).click();
 await page.getByRole('button',{name:'Create Workspace',exact:true}).click();
 const creation=page.getByRole('dialog',{name:'Create Workspace'});
 await creation.getByLabel('Workspace Name').fill('Replacement workspace');
 await creation.getByRole('button',{name:'Create Workspace',exact:true}).click();
 await expect(creation.getByRole('alert')).toContainText('Backend request failed.');
 failCreate=false;
 await creation.getByRole('button',{name:'Retry Creation'}).click();
 await expect(page.getByRole('heading',{name:'Replacement workspace',exact:true})).toBeVisible();
 expect(writes.map(w=>w.workspace_action)).toEqual(['delete','delete','create','create']);
 expect(writes[2].request_id).toBe(writes[3].request_id);
 expect(writes[2].name).toBe(writes[3].name);
});
