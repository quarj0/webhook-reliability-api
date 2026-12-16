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
