import { test, expect } from '@playwright/test';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';
import { parseWorkspaceTeam } from '../../src/lib/workspace-team';

test('live adapter rejects unauthenticated inventory and project reads', async ({ request }) => {
  for (const path of ['/api/dashboard/live', '/api/dashboard/live?section=overview&project=11111111-1111-1111-1111-111111111111']) {
    const response = await request.get(path);
    expect(response.status()).toBe(401);
    expect(response.headers()['cache-control']).toContain('no-store');
  }
});

const workspaceId = '22222222-2222-2222-2222-222222222222';
const projectId = '11111111-1111-1111-1111-111111111111';
function fixtureCookie(token = 'whrctl_fixture_not_a_real_token', expiresAt = Date.now()+60_000*30) {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789';
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', createHash('sha256').update(secret).digest(), iv);
  const payload = JSON.stringify({version:1,token,expiresAt});
  const encrypted = Buffer.concat([cipher.update(payload, 'utf8'), cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString('base64url');
}

test('both actual dashboard entrypoints require current backend-authenticated cookie', async ({ request, page }) => {
  const paths = ['/dashboard', '/dashboard?mode=testing', '/dashboard?mode=production', '/dashboard-test'];
  const cookie = (value: string) => ({ Cookie: 'hookstride_web_session=' + value });
  for (const path of paths) {
    for (const headers of [
      {},
      cookie('invalid-sealed-cookie'),
      cookie(fixtureCookie('whrctl_fixture_not_a_real_token', Date.now()-1)),
      cookie(fixtureCookie('whrctl_fixture_revoked')),
    ]) {
      const result = await request.get(path, {headers, maxRedirects:0});
      expect([302,303,307,308]).toContain(result.status());
      expect(result.headers()['location']).toMatch(/\/login$/);
      expect(await result.text()).not.toContain('Scoped Project API Keys');
    }
    const authenticated = await request.get(path, {headers:cookie(fixtureCookie()), maxRedirects:0});
    expect(authenticated.status()).toBe(200);
  }
  await page.goto('/dashboard?mode=production');
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole('heading', {name:'Scoped API Keys, MFA & Platform Security'})).toHaveCount(0);
});

test('account TOTP is authoritative and visually consistent in Production and Testing', async ({page, context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const user = {id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'};
  let enabled = false, reads = 0;
  await page.route('**/api/dashboard/live**', route => {
    const section = new URL(route.request().url()).searchParams.get('section');
    if (section === 'security') return route.fulfill({json:{keys:[],scope_options:[]}});
    return route.fulfill({json:{user,memberships:[{account_id:workspaceId,account_name:'Fixture',role:'owner'}],
      projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture',name:'Fixture Project',slug:'fixture',environment:'production',role:'owner',is_active:true}],capabilities:{}}});
  });
  await page.route('**/api/dashboard/account**', route => route.fulfill({json:{user,capabilities:{},
    session_page:{sessions:[],has_more:false,next_page:null}}}));
  await page.route('**/api/account/authenticator', route => {
    reads++;
    return route.fulfill({json:{enabled,can_enable:!enabled,can_disable:false,can_rotate:enabled}});
  });
  await page.goto('/dashboard?mode=production&section=security');
  await expect(page.getByTestId('totp-status')).toHaveText('Disabled');
  const enable = page.getByRole('button',{name:'Turn on two-step verification'});
  await expect(enable).toBeVisible();
  await expect(enable).toHaveClass(/bg-indigo-600/);
  await expect(enable).toHaveClass(/text-white/);
  enabled = true;
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByTestId('totp-status')).toHaveText('Enabled');
  await expect(page.getByRole('button',{name:'Turn on two-step verification'})).toHaveCount(0);
  await page.locator('nav').getByRole('button',{name:/^Account Settings/}).click();
  await expect(page.getByTestId('totp-status')).toHaveText('Enabled');
  await page.locator('aside').getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByTestId('totp-status')).toHaveText('Enabled');
  expect(reads).toBeGreaterThanOrEqual(4);
});

test('signed-in Testing signs out the real browser session from the toolbar', async ({ page, context }) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await page.route('**/api/dashboard/live',route=>route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},memberships:[],projects:[],capabilities:{}}}));
  const requests: string[] = [];
  let fail = true;
  await page.route('**/api/auth/logout', route => {
    requests.push(route.request().method());
    return fail
      ? route.fulfill({status:503,json:{detail:'Unavailable'}})
      : route.fulfill({json:{success:true,revocation_unconfirmed:false},
          headers:{'Set-Cookie':'hookstride_web_session=; Path=/; Max-Age=0; HttpOnly'}});
  });
  await page.goto('/dashboard');
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page).toHaveURL(url => url.pathname === '/dashboard' && url.searchParams.get('mode') === 'testing');
  const dashboardUrl = page.url();
  const signOut=page.locator('.hs-dashboard-toolbar').getByRole('button',{name:'Sign out'});
  await signOut.click();
  await expect(page.getByText('Sign-out could not be completed. Please retry.')).toBeVisible();
  await expect(page).toHaveURL(dashboardUrl);
  await expect(signOut).toBeEnabled();
  fail=false;
  await signOut.click();
  await expect(page).toHaveURL(/\/login$/);
  expect(requests).toEqual(['POST','POST']);
  expect((await context.cookies()).find(cookie=>cookie.name==='hookstride_web_session')).toBeUndefined();
});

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
      user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},
      capabilities:{create:true,deletion:true},
      memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner',can_create_project:true}],
      projects:deleted?[]:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}],
    }});
  });
  await page.route('**/api/dashboard/testing**', route => {
    const query=new URL(route.request().url()).searchParams;
    return query.get('section')==='workspaces'
      ? route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[],capabilities:{}}})
      : route.fulfill({status:503,json:{detail:'Testing unavailable.'}});
  });
  await page.route('**/api/dashboard/account?*', route => route.fulfill({status:503,json:{detail:'Account unavailable.'}}));
  await page.goto('/dashboard');
  await expect(page.locator('aside').getByRole('button',{name:'Production',exact:true})).toBeVisible();
  await page.locator('nav').getByRole('button',{name:/^Projects/}).click();
  await expect(page.getByRole('heading',{name:'Backend Project',exact:true})).toBeVisible();
  await expect(page.getByTestId('sidebar-workspace-name')).toHaveText('Fixture Workspace');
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
  await page.locator('nav').getByRole('button',{name:/^Account Settings/}).click();
  await expect(page.getByText('Email changes require your authenticated account service.')).toBeVisible();
  await expect(page.getByRole('button',{name:'Send Verification',exact:true})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Delete Account',exact:true})).toBeDisabled();
  await expect(page.getByLabel('Full Name',{exact:true})).toHaveValue('Fixture User');
  await expect(page.getByRole('heading',{name:'Active Login Sessions (—)'})).toBeVisible();
  await expect(page.getByTestId('preview-email-code')).toHaveCount(0);
  await page.locator('aside').getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByRole('button',{name:'Send Verification',exact:true})).toBeDisabled();
  await expect(page.getByLabel('Full Name',{exact:true})).toHaveValue('Fixture User');
  await expect(page.getByTestId('preview-email-code')).toHaveCount(0);
});

test('authenticated reload keeps Production or Testing without leaking sandbox data into live views', async ({ page, context }) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await page.setViewportSize({width:1366,height:768});
  await page.route('**/api/dashboard/live**', route => {
    if (new URL(route.request().url()).searchParams.has('section')) return route.fulfill({json:{}});
    return route.fulfill({json:{
      user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},
      memberships:[{account_id:workspaceId,account_name:'Live Workspace',role:'owner'}],
      projects:[{id:projectId,account_id:workspaceId,account_name:'Live Workspace',name:'Live Reload Project',slug:'live-reload-project',environment:'production',role:'owner',is_active:true}],
    }});
  });
  await page.route('**/api/dashboard/testing**',route=>route.fulfill({status:404,json:{detail:'Not available'}}));
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/^Projects/}).click();
  await expect(page.getByRole('heading',{name:'Live Reload Project',exact:true})).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading',{name:'Live Reload Project',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Checkout Core',exact:true})).toHaveCount(0);
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByText('Testing is unavailable for this workspace.')).toBeVisible();
  await page.reload();
  await expect(page.getByText('Testing is unavailable for this workspace.')).toBeVisible();
  await expect(page.getByText('Checkout Core',{exact:true})).toHaveCount(0);
  await expect(page.getByRole('heading',{name:'Live Reload Project',exact:true})).toHaveCount(0);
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
  await page.route('**/api/account/authenticator', route => route.fulfill({json:{enabled:true,can_disable:false}}));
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
    return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/API Keys/}).click();
  await expect(page.getByRole('heading',{name:'Authentication & MFA'})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Delivery Network Hardening'})).toBeVisible();
  await expect(page.getByTestId('totp-status')).toHaveText('Enabled');
  await expect(page.getByRole('button',{name:'Turn off two-step verification'})).toHaveCount(0);
  const hardeningPanel = page.getByTestId('delivery-security-posture');
  await expect(hardeningPanel.getByRole('button')).toHaveCount(0);
  await expect(hardeningPanel.getByText('Unavailable',{exact:true})).toHaveCount(2);
  await page.getByRole('button',{name:'Create API Key',exact:true}).click();
  await page.getByLabel('Key Name').fill('Fixture key');
  await expect(page.getByRole('dialog',{name:'Create Scoped API Key'})).toBeVisible();
  await page.getByRole('button',{name:/Permissions \(Scopes\) Full project access/}).click();
  await expect(page.getByRole('group',{name:'Available permissions'}).getByRole('checkbox')).toHaveCount(1);
  await expect(page.getByRole('checkbox',{name:/events:write/})).toBeDisabled();
  await expect(page.getByRole('checkbox',{name:/Full project access/})).toBeChecked();
  await expect(page.getByRole('checkbox',{name:/Full project access/})).toBeDisabled();
  await expect(page.getByText('Send webhook events',{exact:true})).toBeVisible();
  await expect(page.getByText('Send events',{exact:true})).toBeVisible();
  await expect(page.getByText('webhooks:write',{exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'Done',exact:true}).click();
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
  await context.grantPermissions(['clipboard-read','clipboard-write'],{origin:'http://127.0.0.1:3213'});
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const destinationId='55555555-5555-5555-5555-555555555555';
  const secret='whsec_' + Buffer.alloc(32,9).toString('base64');
  const rotated='whsec_' + Buffer.alloc(32,8).toString('base64');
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
          items=[{id:destinationId,name:body.name,url:body.url,is_active:true,signing_protocol:body.signing_protocol,auto_replay_available:true,auto_replay_enabled:false}];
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
    if(url.searchParams.get('section')==='destinations')return route.fulfill({json:{results:items,count:items.length,page:1,hasNext:false,hasPrevious:false,capabilities:{create:true,edit:true,remove:true,rotate:true,test:true,standardWebhooks:true}}});
    if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.getByRole('button',{name:'Add Destination',exact:true}).click();
  await expect(page.getByRole('button',{name:'Register Destination',exact:true})).toBeVisible();
  const dialog=page.getByRole('dialog');
  await dialog.getByLabel('Destination Name').fill('Live Receiver');
  await dialog.getByLabel('HTTPS Receiver URL').fill('https://receiver.example.invalid/webhook');
  await expect(dialog.getByLabel('Signing Protocol')).toHaveValue('hookstride_hmac');
  await dialog.getByLabel('Signing Protocol').selectOption('standard_webhooks');
  await dialog.getByRole('button',{name:'Create Destination',exact:true}).click();
  await expect(page.getByTestId('one-time-destination-secret')).toHaveText(secret);
  const copy=page.getByRole('button',{name:'Copy Signing Secret',exact:true});
  await copy.click();
  await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(secret);
  await page.getByTitle('Toggle Secret Visibility').click();
  await expect(copy).toBeDisabled();
  await expect(page.getByRole('heading',{name:'Live Receiver',exact:true})).toBeVisible();
  const deliveryKey = 'whrk_' + 'a'.repeat(16) + '_' + 'b'.repeat(43);
  const testId = '4d444444-4444-4444-4444-444444444444';
  const requests: Record<string,unknown>[] = [];
  await page.route('**/api/projects/'+projectId+'/destinations/'+destinationId+'/go-test',async route=>{
    const request=route.request();
    expect(request.headers()['x-hookstride-delivery-key']).toBe(deliveryKey);
    const body=request.postDataJSON();
    expect(Object.keys(body)).toEqual(['request_id']);
    requests.push(body);
    if(requests.length===1) return route.fulfill({status:503,json:{detail:'Confirmation unavailable'}});
    return route.fulfill({status:202,json:{id:testId}});
  });
  await page.getByRole('button',{name:'Test',exact:true}).click();
  const testDialog=page.getByRole('dialog',{name:'Send signed test event'});
  await testDialog.getByLabel('Project delivery API key').fill(deliveryKey);
  await testDialog.getByRole('button',{name:'Send signed test'}).click();
  await expect(testDialog.getByRole('alert')).toContainText('Retry this same test');
  await expect(testDialog.getByLabel('Project delivery API key')).toHaveValue('');
  await testDialog.getByRole('button',{name:'Cancel'}).click();
  const navigation=page.locator('nav');
  await navigation.getByRole('button',{name:/Delivery Inspector/}).click();
  await expect(testDialog).toHaveCount(0);
  await navigation.getByRole('button',{name:/Destinations/}).click();
  await page.getByRole('button',{name:'Test',exact:true}).click();
  await testDialog.getByLabel('Project delivery API key').fill(deliveryKey);
  await testDialog.getByRole('button',{name:'Send signed test'}).click();
  await expect(testDialog.getByRole('status')).toContainText('Signed test accepted for delivery');
  await expect(testDialog.getByRole('status')).toContainText(testId);
  expect(requests[0].request_id).toBe(requests[1].request_id);
  await testDialog.getByRole('button',{name:'Done'}).click();
  await page.getByRole('button',{name:'Test',exact:true}).click();
  await testDialog.getByLabel('Project delivery API key').fill(deliveryKey);
  await testDialog.getByRole('button',{name:'Send signed test'}).click();
  await expect(testDialog.getByRole('status')).toContainText('Signed test accepted for delivery');
  expect(requests[2].request_id).not.toBe(requests[1].request_id);
  await testDialog.getByRole('button',{name:'Done'}).click();
  await page.getByRole('button',{name:'Pause',exact:true}).click();
  await expect(page.getByRole('button',{name:'Test',exact:true})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Resume',exact:true})).toBeEnabled();
  await page.getByRole('button',{name:'Resume',exact:true}).click();
  await expect(page.getByRole('button',{name:'Pause',exact:true})).toBeEnabled();
  await page.getByRole('button',{name:'Auto-Replay: Off (Opt-in)',exact:true}).click();
  await expect(page.getByRole('button',{name:'Auto-Replay: Enabled',exact:true})).toBeEnabled();
  await page.getByRole('button',{name:'Edit destination Live Receiver'}).click();
  await dialog.getByLabel('Display name').fill('Renamed Receiver');
  await dialog.getByRole('button',{name:'Save Changes'}).click();
  await expect(page.getByRole('heading',{name:'Renamed Receiver',exact:true})).toBeVisible();
  await page.getByTitle('Rotate Signing Secret').click();
  await expect(page.getByTestId('one-time-destination-secret')).toHaveText(rotated);
  await copy.click();
  await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(rotated);
  await page.getByTitle('Toggle Secret Visibility').click();
  await page.getByRole('button',{name:'Delete destination Renamed Receiver'}).click();
  await dialog.getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(page.getByText('Pause it instead to preserve history.',{exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Renamed Receiver',exact:true})).toBeVisible();
  protectedDelete=false;
  await dialog.getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(page.getByRole('heading',{name:'No outbound destinations yet'})).toBeVisible();
  expect(writes.map(x=>x.destination_action)).toEqual(['create','status','status','auto_replay','edit','rotate','delete','delete']);
  expect(writes.every(x=>x.project_id===projectId)).toBe(true);
  expect(writes[0].signing_protocol).toBe('standard_webhooks');
  expect(writes.slice(1).some(x=>x.signing_protocol!==undefined)).toBe(false);
  const stored=await page.evaluate(()=>JSON.stringify(localStorage));
  expect(stored).not.toContain(secret);
  expect(stored).not.toContain(rotated);
});

test('original API key action layout does not introduce Production-only edit or delete controls',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const id='33333333-3333-3333-3333-333333333333';
  const keys:Record<string,unknown>[]=[{id,name:'Receiver key',masked_key:'whr_…1234',scopes:null,is_active:true,expires_at:'2099-01-01T00:00:00Z',revoked_at:null}];
  const writes:Record<string,unknown>[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON();writes.push(body);
      return route.fulfill({status:400,json:{detail:'Unsupported action'}});
    }
    if(url.searchParams.get('section')==='security')return route.fulfill({json:{keys,canManage:true,create:true,edit:true,remove:true,catalog:{scopes:[]}}});
    if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/API Keys/}).click();
  await expect(page.getByText('Receiver key',{exact:true})).toBeVisible();
  const row=page.getByRole('row').filter({hasText:'Receiver key'});
  await expect(row.locator('time[datetime="2099-01-01T00:00:00Z"]')).toHaveText('01 Jan 2099, 00:00:00 UTC');
  await expect(row.getByRole('button',{name:'Rotate',exact:true})).toBeEnabled();
  await expect(row.getByRole('button',{name:'Revoke',exact:true})).toBeEnabled();
  await expect(row.getByRole('button',{name:'Edit',exact:true})).toHaveCount(0);
  await expect(row.getByRole('button',{name:'Delete',exact:true})).toHaveCount(0);
  expect(writes).toEqual([]);
});

test('source rename keeps the original dialog and only submits the supported display name',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const sourceId='66666666-6666-6666-6666-666666666666';
  let name='Live source',reject=true;
  const writes:unknown[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON();writes.push(body);
      if(reject)return route.fulfill({status:503,json:{detail:'Backend request failed.'}});
      name=body.name;
      return route.fulfill({json:{id:sourceId,name}});
    }
    if(url.searchParams.get('section')==='sources')return route.fulfill({json:{sources:[{id:sourceId,name,provider:'shopify',routing:'rules',is_active:true}],routes:[],capabilities:{renameSource:true}}});
    if(url.searchParams.get('section')==='destinations')return route.fulfill({json:{results:[],count:0,hasNext:false,capabilities:{}}});
    if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'team'}},metrics:null}});
    return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/Inbound Sources/}).click();
  await page.getByRole('button',{name:'Edit source Live source',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'Edit source'});
  await expect(dialog.getByRole('checkbox',{name:'Enable deduplication'})).toBeDisabled();
  await expect(dialog.getByRole('checkbox',{name:'Enable deduplication'})).toHaveJSProperty('indeterminate',true);
  await dialog.getByLabel('Display name').fill('Renamed source');
  await dialog.getByRole('button',{name:'Save Changes'}).click();
  await expect(page.getByText('Update failed',{exact:true})).toBeVisible();
  await expect(dialog).toBeVisible();
  await expect(page.getByText('Live source',{exact:true})).toBeVisible();
  reject=false;
  await dialog.getByRole('button',{name:'Save Changes'}).click();
  await expect(page.getByRole('button',{name:'Edit source Renamed source',exact:true})).toBeEnabled();
  await expect(page.getByRole('button',{name:'Pause',exact:true})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Delete source Renamed source',exact:true})).toBeDisabled();
  expect(writes).toEqual(Array(2).fill({ingress_action:'rename_source',project_id:projectId,source_id:sourceId,name:'Renamed source'}));
});

test('Production uses the original dashboard layout with live reads and no mock mutations',async({page,context})=>{
 await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
 const sourceId='66666666-6666-6666-6666-666666666666',destinationId='77777777-7777-7777-7777-777777777777';
 const eventId='88888888-8888-8888-8888-888888888888';
 const event={id:eventId,event_type:'payment.succeeded',endpoint:destinationId,destination_name:'Live receiver',status:'delivered',origin:'incoming',attempt_count:3,idempotency_key:'idem-fixture',last_http_status:200,last_receiver_response_ms:230.5,payload_preview:'{"token":"[REDACTED]","type":"fixture.payment"}',created_at:'2026-12-16T12:00:00Z'};
 const heldId='99999999-9999-4999-8999-999999999999',expiredId='99999999-9999-4999-8999-999999999998';
 const expiry='2026-12-17T12:00:00Z';
 const held={id:heldId,event_type:event.event_type,endpoint:destinationId,destination_name:event.destination_name,origin:event.origin,created_at:event.created_at,delivered_at:null,status:'held_for_credits',transport:'http',attempt_count:0,credit_hold_expires_at:expiry};
 const expired={...held,id:expiredId,status:'expired_for_credits',transport:'polling'};
 const writes:unknown[]=[];
 await page.route('**/api/dashboard/live**',async route=>{
  const req=route.request(),url=new URL(req.url());
  if(req.method()!=='GET'){writes.push(req.postDataJSON());return route.fulfill({status:400,json:{detail:'Unexpected mutation'}});}
  const section=url.searchParams.get('section');
  if(section==='sources')return route.fulfill({json:{sources:[{id:sourceId,name:'Live source',provider:'shopify',routing:'rules',is_active:true,ingest_url:'https://api.example.invalid/ingest/v2/'+sourceId+'/'}],routes:[{id:'route-fixture',source:sourceId,endpoint:destinationId,event_pattern:'*',is_active:true}],destinations:[],destinationPage:1,hasNext:false,hasPrevious:false}});
  if(section==='destinations')return route.fulfill({json:{results:[{id:destinationId,name:'Live receiver',url:'https://receiver.example.invalid',is_active:true,auto_replay_enabled:false}],count:1,hasNext:false,capabilities:{}}});
  if(section==='logs'){
   const status=url.searchParams.get('status');
   const rows=[event,held,expired].filter(item=>!status||item.status===status);
   return route.fulfill({json:{results:rows,count:rows.length,hasNext:false}});
  }
  if(section==='event-detail'&&url.searchParams.get('event')!==eventId){
   const receipt=url.searchParams.get('event')===heldId?held:expired;
   return route.fulfill({json:{event:receipt,attempts:[],payload_json:null}});
  }
  if(section==='event-detail')return route.fulfill({json:{event,endpoint_url:'https://receiver.example.invalid',payload_json:'{"id":9007199254740993,"token":"[REDACTED]"}',inbound:{source_id:sourceId,provider:'custom',received_at:'2026-12-16T11:59:58Z'},attempts:[{attempt_number:3,status_code:200,duration_ms:null,receiver_response_ms:230.5,created_at:'2026-12-16T13:00:10+01:00',observed_network_path:'egress_proxy',observed_connection_reused:true,request_headers:{'Content-Type':'application/json'}},{attempt_number:2,status_code:503,duration_ms:null,receiver_response_ms:17,created_at:'2026-12-16T12:00:05Z',observed_network_path:'egress_proxy',observed_connection_reused:false,observed_dns_ms:0.25,observed_connect_ms:0.5,observed_tls_ms:2.75,observed_tls_peer:'receiver',request_headers:{}},{attempt_number:1,status_code:503,duration_ms:null,receiver_response_ms:18,created_at:'2026-12-16T12:00:00Z',request_headers:{}}]}});
  if(section==='overview')return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_used:3,event_quota:250000}},metrics:{events:{total:17,terminal_success_rate:100}}}});
  if(section==='security')return route.fulfill({json:{keys:[],canManage:false,create:false}});
  return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
 });
 await page.goto('/dashboard');
 const nav=page.locator('nav');
 await expect(page.getByText('Total Accepted (24h)',{exact:true})).toBeVisible();
 await expect(page.getByText('17',{exact:true})).toBeVisible();
 await nav.getByRole('button',{name:/Inbound Sources/}).click();
 await expect(page.getByText('Live source',{exact:true}).first()).toBeVisible();
 await expect(page.getByRole('button',{name:'Compact Table',exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:'New Source',exact:true})).toBeDisabled();
 await expect(page.getByRole('button',{name:'Edit source Live source',exact:true})).toBeDisabled();
 await nav.getByRole('button',{name:/Routing & Transforms/}).click();
 await expect(page.getByRole('heading',{name:'Routing Rule Preview'})).toBeVisible();
 await expect(page.getByRole('button',{name:'Add Connection',exact:true})).toBeDisabled();
 await nav.getByRole('button',{name:/Delivery Inspector/}).click();
 await expect(page.getByText(/230.5ms/)).toBeVisible();
 await expect(page.locator('time[datetime="2026-12-16T12:00:00Z"]').first()).toHaveText('16 Dec 2026, 12:00:00 UTC');
 await expect(page.getByText('{"token":"[REDACTED]","type":"fixture.payment"}',{exact:true})).toBeVisible();
 const queryRequest=page.waitForRequest(req=>new URL(req.url()).searchParams.get('q')==='200');
 await page.getByRole('button',{name:'200',exact:true}).click();
 await queryRequest;
 const exactRequest=page.waitForRequest(req=>{const u=new URL(req.url());return u.searchParams.get('http_status')==='200'&&!u.searchParams.has('q')});
 await page.getByRole('button',{name:'Search scope'}).click();
 await page.getByRole('option',{name:'Scope: Exact HTTP Status'}).click();
 await exactRequest;
 await expect(page.getByText(eventId,{exact:true})).toBeVisible();
 await page.getByText(eventId,{exact:true}).click();
 await expect(page.getByText('idem-fixture',{exact:true})).toBeVisible();
 await expect(page.getByText(/Receiver 230.5ms/)).toBeVisible();
 await expect(page.getByText('Reused connection',{exact:true}).first()).toBeVisible();
 await expect(page.getByText('Receiver DNS/TCP not visible via proxy.',{exact:true}).first()).toBeVisible();
 await expect(page.getByText('DNS (proxy): 0.25 ms',{exact:true})).toBeVisible();
 await expect(page.getByText('TCP (proxy): 0.5 ms',{exact:true})).toBeVisible();
 await expect(page.getByText('TLS (receiver): 2.75 ms',{exact:true})).toBeVisible();
 await expect(page.getByText('DNS (client): Not recorded',{exact:true})).toBeVisible();
 await expect(page.locator('time[datetime="2026-12-16T13:00:10+01:00"]')).toHaveText('16 Dec 2026, 12:00:10 UTC');
 await expect(page.locator('time[datetime="2026-12-16T13:00:10+01:00"]')).toHaveAttribute('title','2026-12-16T12:00:10.000Z');
 await expect(page.locator('time[datetime="2026-12-16T11:59:58Z"]')).toHaveText('16 Dec 2026, 11:59:58 UTC');

 await expect(page.getByText('{"id":9007199254740993,"token":"[REDACTED]"}',{exact:true})).toBeVisible();
 await page.keyboard.press('Escape');
 await page.getByRole('button',{name:'Clear',exact:true}).click();
 for(const [id,caption,label,backendStatus,other] of [[heldId,'Accepted and waiting for credits. No delivery has been attempted.','Held for credits','held_for_credits',expiredId],[expiredId,'Expired without delivery or charge. The payload was removed; the receipt is kept.','Expired awaiting credits','expired_for_credits',heldId]]){
  const statusRequest=page.waitForRequest(req=>{const u=new URL(req.url());return u.searchParams.get('section')==='logs'&&u.searchParams.get('project')===projectId&&u.searchParams.get('status')===backendStatus});
  await page.getByRole('button',{name:'Delivery status'}).click();
  await page.getByRole('option',{name:label,exact:true}).click();
  await statusRequest;
  const row=page.getByRole('row').filter({hasText:id});
  await expect(row).toBeVisible();
  await expect(page.getByRole('row').filter({hasText:other})).toHaveCount(0);
  await expect(page.getByRole('row').filter({hasText:eventId})).toHaveCount(0);
  await expect(row.getByText('Not attempted',{exact:true})).toBeVisible();
  await expect(row.getByRole('button',{name:'Replay',exact:true})).toHaveCount(0);
  await expect(row.getByText(id===heldId?'Payload not shown while held':'Payload removed',{exact:true})).toBeVisible();
  await row.click();
  await expect(page.getByText(caption,{exact:true})).toBeVisible();
  await expect(page.locator(`time[datetime="${expiry}"]`)).toHaveText('17 Dec 2026, 12:00:00 UTC');
  await expect(page.locator(`time[datetime="${expiry}"]`)).toHaveAttribute('title','2026-12-17T12:00:00.000Z');
  await expect(page.getByRole('button',{name:'Replay Event',exact:true})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Copy Payload',exact:true})).toHaveCount(0);
  await page.keyboard.press('Escape');
 }
 await nav.getByRole('button',{name:/DLQ & Auto-Replay/}).click();
 await expect(page.getByText('No failed or retrying events in the loaded history.',{exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Configure Policies',exact:true}).click();
 await expect(page.getByRole('heading',{name:'Live receiver',exact:true})).toBeVisible();
 await nav.getByRole('button',{name:/Workspace & Team/}).click();
 await expect(page.getByRole('heading',{name:'Organization Profile'})).toBeVisible();
 await expect(page.getByRole('heading',{name:'Invite Team Collaborator'})).toBeVisible();
 await expect(page.getByRole('button',{name:'Send Workspace Invite'})).toBeDisabled();
 await nav.getByRole('button',{name:/Account Settings/}).click();
 await expect(page.getByRole('heading',{name:'Personal Profile'})).toBeVisible();
 await expect(page.getByRole('button',{name:'Delete Account',exact:true})).toBeDisabled();
 await nav.getByRole('button',{name:/Customer Portal/}).click();
 await page.getByRole('button',{name:'Switch to Testing Sandbox',exact:true}).click();
 await nav.getByRole('button',{name:/Account Settings/}).click();
 await expect(page.getByRole('heading',{name:'Personal Profile'})).toBeVisible();
 expect(writes).toEqual([]);
 expect(await page.evaluate(()=>Object.keys(localStorage).filter(k=>k.startsWith('hookstride.dashboard.preview.v2:Production:')))).toEqual([]);
});


test('account route rejects anonymous reads and cross-origin writes', async ({ request }) => {
  const read = await request.get('/api/dashboard/account');
  expect(read.status()).toBe(401);
  expect(read.headers()['cache-control']).toContain('no-store');
  for (const method of ['PATCH', 'POST']) {
    const response = await request.fetch('/api/dashboard/account', {
      method, headers: { origin: 'https://unrelated.example' }, data: {},
    });
    expect(response.status()).toBe(403);
    expect(response.headers()['cache-control']).toContain('no-store');
  }
});

test('authenticated account controls use scoped backend data in both environments', async ({ page, context }) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const current = '55555555-5555-5555-5555-555555555555';
  const other = '66666666-6666-6666-6666-666666666666';
  const extra = '77777777-7777-7777-7777-777777777777';
  const publicIdentity = '70ab5928-40d4-4d30-8f20-9f75851fc912';
  let user = { id:publicIdentity, public_id:publicIdentity, email:'fixture@example.invalid', first_name:'Fixture', last_name:'User',
    date_joined:'2026-08-14T12:15:00Z', authentication_method:'google' };
  let revoked = false;
  let failRevoke = true;
  let failDeletion = true;
  const writes: unknown[] = [];
  await page.route('**/api/dashboard/live**', route => {
    if (new URL(route.request().url()).searchParams.has('section'))
      return route.fulfill({json:{usage:{allowance:{effective_plan:'free',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user, memberships:[], projects:[], capabilities:{create:false,deletion:false}}});
  });
  const session = (id: string, isCurrent: boolean) => ({
    id, current:isCurrent, device:isCurrent?'Current browser':id === other?'Other browser':null,
    ip:isCurrent?'1.1.1.1':null, metadata_source:isCurrent?'frontend_edge':null, last_active:null,
    created_at:'2026-12-16T00:00:00Z', expires_at:'2026-12-18T00:00:00Z',
  });
  await page.route('**/api/dashboard/testing**', route => {
    const query = new URL(route.request().url()).searchParams;
    return route.fulfill({json:query.get("section")==="workspaces"
      ? {user,memberships:[],projects:[],capabilities:{}}
      : {projects:[],limit:1}});
  });
  await page.route('**/api/dashboard/account**', route => {
    const req = route.request();
    if (req.method() === 'PATCH') {
      const body = req.postDataJSON();
      writes.push(body);
      user = {...user, first_name:'Updated', last_name:'Name'};
      return route.fulfill({json:{user}});
    }
    if (req.method() === 'POST') {
      writes.push(req.postDataJSON());
      if (failRevoke) return route.fulfill({ status:503, json:{detail:'Retry session revocation.'} });
      revoked = true;
      return route.fulfill({status:204,body:''});
    }
    const second = new URL(req.url()).searchParams.get('page') === '2';
    return route.fulfill({json:{user, capabilities:{profile:true,deletion:true}, session_page: {
      sessions:second?[session(extra,false)]:[session(current,true), ...(revoked?[]:[session(other,false)])],
      has_more:!second, next_page:second?null:2,
    }}});
  });
  await page.route('**/api/account/deletion', route => {
    expect(route.request().method()).toBe('DELETE');
    writes.push(route.request().postDataJSON());
    return failDeletion
      ? route.fulfill({status:403,json:{detail:'Sign in again before deleting your account.'}})
      : route.fulfill({status:202,json:{detail:''}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/^Account Settings/}).click();
  await expect(page.getByRole('heading',{name:'Active Login Sessions (2+)'})).toBeVisible();
  await expect(page.getByText(publicIdentity,{exact:true})).toBeVisible();
  await expect(page.getByText('IP: 1.1.1.1',{exact:false})).toBeVisible();
  await expect(page.getByText('IP: Not recorded',{exact:false}).first()).toBeVisible();
  await expect(page.getByText('Google OAuth',{exact:true})).toBeVisible();
  await expect(page.getByText('2026-08-14',{exact:true})).toBeVisible();
  await expect(page.getByText('Current browser')).toBeVisible();
  await expect(page.getByText('Other browser')).toBeVisible();
  await expect(page.getByRole('button',{name:'Revoke Session'})).toHaveCount(1);
  await page.getByRole('button',{name:'Load more'}).click();
  await expect(page.getByRole('heading',{name:'Active Login Sessions (3)'})).toBeVisible();
  await expect(page.getByText('Unknown device')).toBeVisible();

  const name = page.getByLabel('Full Name',{exact:true});
  await name.fill('Updated Name');
  await page.getByRole('button',{name:'Save',exact:true}).click();
  await expect(name).toHaveValue('Updated Name');
  await expect(page.getByText('Profile Updated')).toBeVisible();
  const otherRow = page.locator('div.flex.flex-wrap.items-center.justify-between').filter({hasText:'Other browser'});
  await otherRow.getByRole('button',{name:'Revoke Session'}).click();
  await expect(page.getByText('Retry session revocation.')).toBeVisible();
  await expect(page.getByText('Other browser')).toBeVisible();
  failRevoke = false;
  await otherRow.getByRole('button',{name:'Revoke Session'}).click();
  await expect(page.getByText('Other browser')).toHaveCount(0);
  await expect(page.getByText('Current browser')).toBeVisible();
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect(name).toHaveValue('Updated Name');
  await expect(page.getByText('Google OAuth',{exact:true})).toBeVisible();
  await expect(page.getByText('2026-08-14',{exact:true})).toBeVisible();
  await expect(page.getByText('Current browser')).toBeVisible();
  await expect(page.getByRole('button',{name:'Send Verification',exact:true})).toBeDisabled();
  await expect(page.getByTestId('preview-email-code')).toHaveCount(0);
  const accountStorage = await page.evaluate(() => Object.values(localStorage).join(' '));
  expect(accountStorage).not.toContain('Updated Name');
  expect(accountStorage).not.toContain('fixture@example.invalid');
  expect(accountStorage).not.toContain(other);

  await page.getByRole('button',{name:'Delete Account',exact:true}).click();
  const confirmation = page.getByPlaceholder(user.email);
  await confirmation.fill(' '+user.email);
  await expect(page.getByRole('button',{name:'Permanently Delete Account'})).toBeDisabled();
  await confirmation.fill(user.email);
  await page.getByRole('button',{name:'Permanently Delete Account'}).click();
  await expect(page.getByText('Sign in again before deleting your account.')).toBeVisible();
  await expect(page.getByRole('heading',{name:'Delete Account Permanently'})).toBeVisible();
  failDeletion = false;
  await page.getByRole('button',{name:'Permanently Delete Account'}).click();
  await expect(page).toHaveURL(/\/account\/deletion\/complete$/);
  expect(writes).toEqual([
    {full_name:'Updated Name'}, {session_id:other}, {session_id:other},
    {confirmation_email:user.email}, {confirmation_email:user.email},
  ]);
});

test('workspace owners save the live name before the sidebar updates',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  let name='Fixture Workspace';
  let role='owner';
  let fail=true;
  const writes: unknown[]=[];
  await page.route('**/api/dashboard/live**',route=>{
    if(new URL(route.request().url()).searchParams.has('section'))return route.fulfill({status:503,json:{}});
    return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},capabilities:{},memberships:[{account_id:workspaceId,account_name:name,role}],projects:[]}});
  });
  await page.route('**/api/workspaces/'+workspaceId,route=>{
    expect(route.request().method()).toBe('PATCH');
    const input=route.request().postDataJSON();
    writes.push(input);
    if(fail)return route.fulfill({status:403,json:{detail:'Permission denied.'}});
    name=input.name;
    return route.fulfill({json:{id:workspaceId,name,role}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/^Workspace & Team/}).click();
  const label=page.getByTestId('sidebar-workspace-name');
  const input=page.getByLabel('Workspace Name',{exact:true});
  const save=page.getByRole('button',{name:'Save',exact:true});
  await expect(label).toHaveText(name);
  await input.fill('Updated Organization');
  await expect(label).toHaveText(name);
  await save.click();
  await expect(page.getByText('Workspace update failed',{exact:true})).toBeVisible();
  await expect(label).toHaveText(name);
  fail=false;
  await save.click();
  await expect(label).toHaveText('Updated Organization');
  await expect(page.getByRole('button',{name:'Send Workspace Invite'})).toBeDisabled();
  role='viewer';
  await page.reload();
  await page.locator('nav').getByRole('button',{name:/^Workspace & Team/}).click();
  await expect(label).toHaveText('Updated Organization');
  await expect(input).toBeDisabled();
  await expect(save).toBeDisabled();
  expect(writes).toEqual([{name:'Updated Organization'},{name:'Updated Organization'}]);
});

test('roster accepts older APIs but invites require explicit backend eligibility',()=>{
  const roster={
    account:{id:workspaceId,name:'Fixture Workspace'},
    role:'admin',
    members:[{id:projectId,email:'member@example.invalid',role:'viewer'}],
    invitations:[],
  };
  expect(parseWorkspaceTeam(roster,workspaceId)).toMatchObject({id:workspaceId,canInvite:false,members:roster.members});
  expect(parseWorkspaceTeam({...roster,can_invite:false},workspaceId)?.canInvite).toBe(false);
  expect(parseWorkspaceTeam({...roster,can_invite:'true'},workspaceId)?.canInvite).toBe(false);
  expect(parseWorkspaceTeam({...roster,can_invite:true},workspaceId)?.canInvite).toBe(true);
  expect(parseWorkspaceTeam(roster,projectId)).toBeNull();
});

test('workspace team read requires authentication',async({request})=>{
  const response=await request.get('/api/control/workspaces/'+workspaceId+'/team');
  expect(response.status()).toBe(401);
  expect(response.headers()['cache-control']).toContain('no-store');
});

test('the existing workspace team table and invite form use the live roster',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  let role='admin';
  let inviteAllowed=true;
  let inviteFails=true;
  let invitation=false;
  let reads=0;
  const writes: unknown[]=[];
  const id='33333333-3333-4333-8333-333333333333';
  await page.route('**/api/dashboard/live',route=>route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},
    memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role}],projects:[],capabilities:{}}}));
  await page.route('**/api/control/workspaces/'+workspaceId+'/team',route=>{
    const request=route.request();
    if(request.method()==='POST'){
      writes.push(request.postDataJSON());
      if(inviteFails)return route.fulfill({status:429,json:{detail:'Invitation limit reached.'}});
      invitation=true;
      return route.fulfill({status:201,json:{id,sent:true}});
    }
    reads++;
    return route.fulfill({json:{id:workspaceId,role,canInvite:inviteAllowed,
      members:[{id,email:'owner@example.invalid',role:'owner'}],
      invitations:invitation?[{id,email:'member@example.invalid',role:'viewer'}]:[]}});
  });
  await page.goto('/dashboard');
  const openTeam=()=>page.locator('nav').getByRole('button',{name:/^Workspace & Team/}).click();
  await openTeam();
  await expect(page.getByRole('row',{name:/owner@example.invalid/})).toBeVisible();
  const field=page.getByPlaceholder('colleague@company.com');
  const send=page.getByRole('button',{name:'Send Workspace Invite'});
  await expect(page.getByRole('option',{name:'Role: Admin'})).toBeDisabled();
  await page.locator('form').getByRole('combobox').selectOption('Viewer');
  await field.fill('member@example.invalid');
  await send.click();
  await expect(page.getByText('Invitation not confirmed',{exact:true})).toBeVisible();
  await expect(page.getByRole('row',{name:/member@example.invalid/})).toHaveCount(0);
  inviteFails=false;
  await send.click();
  const row=page.getByRole('row',{name:/member@example.invalid.*Pending Invite/});
  await expect(row).toBeVisible();
  await expect(row.getByRole('button',{name:/Remove member/})).toBeEnabled();
  await expect(field).toHaveValue('');
  expect(writes).toEqual([{email:'member@example.invalid',role:'viewer'},{email:'member@example.invalid',role:'viewer'}]);
  inviteAllowed=false;
  await page.reload();
  await openTeam();
  await expect(row).toBeVisible();
  await expect(send).toBeDisabled();
  // A viewer never requests an admin-only roster.
  role='viewer';
  const before=reads;
  await page.reload();
  await openTeam();
  await expect(page.getByText('Workspace team unavailable.',{exact:true})).toBeVisible();
  await expect(send).toBeDisabled();
  expect(reads).toBe(before);
  expect(await page.evaluate(()=>Object.keys(localStorage).filter(k=>k.startsWith('hookstride.dashboard.preview.v2:Production:')))).toEqual([]);
});

test('Production source setup uses only authenticated project capabilities', async ({ page, context }) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const destination = '33333333-3333-3333-3333-333333333333';
  const source = '44444444-4444-4444-4444-444444444444';
  const secret = 'synthetic-signing-secret-local-only';
  const writes: unknown[] = [];
  let nativeSetup: unknown = ['checkout', 'sumsub', 'braintree'];
  await page.route('**/api/dashboard/live**', async route => {
    const request = route.request();
    if (request.method() === 'POST') {
      writes.push(request.postDataJSON());
      return route.fulfill({status:201,json:{source:{id:source,runtime:'go',provider:'checkout',ingest_url:'https://ingress.example.test/ingest/v2/'+source+'/'}}});
    }
    switch (new URL(request.url()).searchParams.get('section')) {
      case 'sources': return route.fulfill({json:{sources:writes.length ? [{id:source,name:'Fixture Checkout source',provider:'checkout',is_active:true,ingest_url:'https://ingress.example.test/ingest/v2/'+source+'/'}] : [],routes:[],capabilities:{createSource:true},nativeSetupProviders:nativeSetup}});
      case 'destinations': return route.fulfill({json:{results:[{id:destination,name:'Fixture active receiver',is_active:true}]}});
      case null: return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},memberships:[],capabilities:{},projects:[
        {id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'developer',is_active:true},
      ]}});
      default: return route.fulfill({json:{results:[]}});
    }
  });
  await page.route('**/api/public-source-catalog',route=>route.abort());
  await page.goto('/dashboard?mode=production&section=sources');
  const add = page.getByRole('button',{name:'New Source', exact:true});
  await add.click();
  const dialog = page.getByRole('dialog',{name:'Create Inbound Webhook Source'});
  const provider = dialog.getByRole('combobox',{name:'Provider'});
  await expect(provider.getByRole('option',{name:'Checkout.com',exact:true})).toHaveCount(1);
  await expect(provider.getByRole('option',{name:'Sumsub',exact:true})).toHaveCount(1);
  await expect(provider.getByRole('option',{name:/Braintree|Medusa Cloud|GitBucket/})).toHaveCount(0);
  await dialog.getByLabel('Source Display Name').fill('Fixture Checkout source');
  await dialog.getByLabel('Provider Signing Secret').fill(secret);
  await dialog.getByRole('button',{name:'Provision Source URL'}).click();
  expect(writes).toEqual([]);
  await dialog.getByLabel('Destination').selectOption(destination);
  await dialog.getByRole('button',{name:'Provision Source URL'}).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText('Fixture Checkout source',{exact:true}).first()).toBeVisible();
  expect(writes).toEqual([{ingress_action:'create_source',project_id:projectId,name:'Fixture Checkout source',provider:'checkout',signing_secret:secret,default_destination:destination}]);
  expect(await page.evaluate(secret => JSON.stringify({...localStorage,...sessionStorage}).includes(secret),secret)).toBe(false);
  expect(await page.locator('body').innerText()).not.toContain(secret);
  nativeSetup = ['checkout', {invalid:true}];
  await page.reload();
  await expect(add).toBeDisabled();
});

test('Custom HMAC requires the live Go capability and exposes a generated secret only once', async ({page,context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const destination = '33333333-3333-3333-3333-333333333333';
  const source = '44444444-4444-4444-4444-444444444444';
  const secret = 'fixture-custom-secret-only-once';
  const url = 'https://ingress.example.test/ingest/v2/'+source+'/';
  const writes: unknown[] = [];
  let enabled = false;
  await page.route('**/api/dashboard/live**', async route => {
    const req = route.request();
    if (req.method() === 'POST') {
      writes.push(req.postDataJSON());
      return route.fulfill({status:201,json:{source:{id:source,runtime:'go',provider:'custom',ingest_url:url},signing_secret:secret}});
    }
    switch (new URL(req.url()).searchParams.get('section')) {
      case 'sources': return route.fulfill({json:{sources:writes.length ? [{id:source,name:'Custom fixture',provider:'custom',is_active:true,ingest_url:url}]:[],routes:[],capabilities:{createSource:true},nativeSetupProviders:[],customSetupAvailable:enabled}});
      case 'destinations': return route.fulfill({json:{results:[{id:destination,name:'Fixture active receiver',is_active:true}]}});
      case null: return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},memberships:[],capabilities:{},projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'developer',is_active:true}]}});
      default: return route.fulfill({json:{results:[]}});
    }
  });
  await page.goto('/dashboard?mode=production&section=sources');
  const add = page.getByRole('button',{name:'New Source',exact:true});
  await expect(add).toBeDisabled();
  enabled = true;
  await page.reload();
  await add.click();
  const dialog = page.getByRole('dialog',{name:'Create Inbound Webhook Source'});
  await expect(dialog.getByRole('option',{name:'Custom HMAC',exact:true})).toHaveCount(1);
  await expect(dialog.getByLabel('Provider Signing Secret')).toHaveCount(0);
  await dialog.getByLabel('Source Display Name').fill('Custom fixture');
  await dialog.getByLabel('Destination').selectOption(destination);
  await dialog.getByRole('button',{name:'Provision Source URL'}).click();
  const receipt = page.getByRole('dialog',{name:'Custom HMAC signing secret'});
  await expect(receipt.getByText(secret,{exact:true})).toBeVisible();
  await receipt.getByRole('button',{name:'Done'}).click();
  await expect(page.getByText('Custom fixture',{exact:true}).first()).toBeVisible();
  expect(writes).toEqual([{ingress_action:'create_source',project_id:projectId,name:'Custom fixture',provider:'custom',default_destination:destination}]);
  expect(await page.evaluate(secret=>JSON.stringify({...localStorage,...sessionStorage}).includes(secret),secret)).toBe(false);
  await expect(page.getByText(secret,{exact:true})).toHaveCount(0);
});

test('signed-in account confirms email with backend and refreshes the account', async ({page,context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  let user = {id: 12, email:'old-fixture@example.invalid', first_name:'Fixture',last_name:'User'};
  const newEmail = 'updated-fixture@example.invalid';
  let reauth = true;
  let wrong = true;
  let cancelFails = true;
  const first = 'a'.repeat(64), second = 'b'.repeat(64);
  let pending: {pending_email: string; expires_at: string; challenge: string} | null = null;
  let generation = first;
  const writes: unknown[] = [];
  await page.route('**/api/dashboard/live**', route => route.fulfill({json:{user,memberships:[],projects:[],capabilities:{create:false,deletion:false}}}));
  await page.route('**/api/dashboard/account**', route => route.fulfill({json:{
    user,capabilities:{profile:true,deletion:true,emailChange:true},session_page:{sessions:[],has_more:false,next_page:null},
  }}));
  await page.route('**/api/account/authenticator', route => route.fulfill({json:{enabled:false,can_disable:false}}));
  await page.route('**/api/account/email-change', route => {
    if (route.request().method() === 'GET') return route.fulfill({json:{pending}});
    writes.push(route.request().postDataJSON());
    if (route.request().method() === 'DELETE') {
      if (cancelFails) return route.fulfill({status:503,json:{detail:'Unavailable'}});
      pending = null;
      generation = second;
      return route.fulfill({status:204});
    }
    if (reauth) return route.fulfill({status:403,json:{detail:'Sign in again in this browser before changing your email.'}});
    pending = {pending_email:newEmail, expires_at:new Date(Date.now()+600_000).toISOString(), challenge:generation};
    return route.fulfill({status:202,json:pending});
  });
  await page.route('**/api/account/email-change/confirm', route => {
    writes.push(route.request().postDataJSON());
    if (wrong) return route.fulfill({status:400,json:{code:['Invalid verification code.']}});
    user = {...user,email:newEmail};
    pending = null;
    return route.fulfill({json:{email:newEmail}});
  });
  await page.goto('/dashboard?mode=production&section=account');
  await expect(page.getByText(user.email,{exact:true}).first()).toBeVisible();
  await page.getByLabel('New Email Address').fill(newEmail);
  await page.getByRole('button',{name:'Send Verification'}).click();
  await expect(page.getByText(/Sign in again in this browser/)).toBeVisible();
  reauth = false;
  await page.getByRole('button',{name:'Send Verification'}).click();
  await expect(page.getByText(/Enter the six-digit code sent to/)).toBeVisible();
  await page.reload();
  await expect(page.getByText(/Enter the six-digit code sent to/)).toBeVisible();
  await page.getByRole('button',{name:'Use a different address'}).click();
  await expect(page.getByText('Could not cancel email change. Try again.')).toBeVisible();
  await expect(page.getByLabel('Verification code')).toBeVisible();
  cancelFails = false;
  await page.getByRole('button',{name:'Use a different address'}).click();
  await expect(page.getByText('Email change canceled.')).toBeVisible();
  await page.getByLabel('New Email Address').fill(newEmail);
  await page.getByRole('button',{name:'Send Verification'}).click();
  await expect(page.getByText(/Enter the six-digit code sent to/)).toBeVisible();
  await page.getByLabel('Verification code').fill('123456');
  await page.getByRole('button',{name:'Verify & Switch'}).click();
  await expect(page.getByText('Invalid verification code.')).toBeVisible();
  await expect(page.getByText('old-fixture@example.invalid',{exact:true}).first()).toBeVisible();
  wrong = false;
  await page.getByLabel('Verification code').fill('654321');
  await page.getByRole('button',{name:'Verify & Switch'}).click();
  await expect(page.getByText(/Your primary email changed/)).toBeVisible();
  await expect(page.getByText(newEmail,{exact:true}).first()).toBeVisible();
  expect(writes).toEqual([{email:newEmail},{email:newEmail},{challenge:first},{challenge:first},{email:newEmail},{code:'123456',challenge:second},{code:'654321',challenge:second}]);
  expect(await page.evaluate(() => JSON.stringify({...localStorage,...sessionStorage}))).not.toContain(newEmail);
  expect(await page.evaluate(() => JSON.stringify({...localStorage,...sessionStorage}))).not.toContain(second);
});

test('signed-in MFA honors backend policy and only displays new recovery codes once', async ({page,context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const user = {id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'};
  let enabled = true;
  let canDisable = false;
  let canEnable = false;
  let statusAvailable = false;
  let enrollments = 0;
  const attempts: unknown[]=[];
  const codes = ['test-recovery-code-one','test-recovery-code-two'];
  const writes: unknown[] = [];
  await page.route('**/api/dashboard/live**', route => route.fulfill({json:{user,memberships:[],projects:[],capabilities:{create:false,deletion:false}}}));
  await page.route('**/api/dashboard/account**', route => route.fulfill({json:{
    user,capabilities:{profile:true,deletion:true,emailChange:true},session_page:{sessions:[],has_more:false,next_page:null},
  }}));
  await page.route('**/api/account/authenticator', route => {
    if (!statusAvailable) {
      return route.fulfill({status:503,json:{detail:'Authenticator settings are unavailable.'}});
    }
    return route.fulfill({json:{enabled,can_disable:canDisable,can_enable:canEnable,can_rotate:enabled}});
  });
  await page.route('**/api/account/authenticator/recovery-codes', route => {
    writes.push(route.request().postDataJSON());
    return route.fulfill({json:{recovery_codes:codes}});
  });
  await page.route('**/api/auth/mfa/settings', route => {
    const payload = route.request().postDataJSON();
    writes.push(payload);
    if (payload.action === 'disable') enabled = false;
    return route.fulfill({json:{success:true}});
  });
  await page.route('**/api/auth/mfa/enroll', route => {
    enrollments++;
    return route.fulfill({json:{
      uri:'otpauth://totp/Fixture?secret=JBSWY3DPEHPK3PXP',secret:'JBSWY3DPEHPK3PXP',
    }});
  });
  await page.route('**/api/auth/mfa/complete', route => {
    const request=route.request().postDataJSON();
    attempts.push(request);
    if (request.code === '111111') return route.fulfill({status:400,json:{detail:'Invalid verification code.'}});
    enabled = true;
    return route.fulfill({json:{success:true,recovery_codes:['fixture-enrollment-recovery']}});
  });
  await page.goto('/dashboard?mode=production&section=account');
  await expect(page.getByText('Authenticator settings are unavailable.')).toBeVisible();
  statusAvailable = true;
  await page.getByText('Authenticator settings are unavailable.').getByRole('button',{name:'Retry'}).click();
  await expect(page.getByText('TOTP Authenticator App',{exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'Turn off two-step verification'})).toHaveCount(0);
  canDisable = true;
  await page.reload();
  await expect(page.getByRole('button',{name:'Turn off two-step verification'})).toBeVisible();
  await page.getByRole('button',{name:'Rotate recovery codes'}).click();
  await page.getByLabel('Current authenticator or recovery code').fill('123456');
  await page.getByRole('button',{name:'Confirm rotation'}).click();
  const recovery = page.getByRole('dialog',{name:'Save your new recovery codes'});
  await expect(recovery).toContainText(codes[0]);
  await recovery.getByRole('button',{name:'Done'}).click();
  await expect(recovery).toHaveCount(0);
  expect(await page.evaluate(() => JSON.stringify(localStorage) + JSON.stringify(sessionStorage))).not.toContain(codes[0]);
  await page.getByRole('button',{name:'Turn off two-step verification'}).click();
  await page.getByLabel('Current authenticator or recovery code').fill('654321');
  await page.getByRole('button',{name:'Confirm turn off'}).click();
  await expect(page.getByText('Authenticator setup is unavailable on this server.')).toBeVisible();
  await expect(page.getByRole('button',{name:'Turn on two-step verification'})).toHaveCount(0);
  expect(writes).toEqual([{code:'123456'},{action:'disable',code:'654321'}]);
  canEnable = true;
  await page.reload();
  await expect(page.getByRole('button',{name:'Turn on two-step verification'})).toBeVisible();
  const originalUrl=page.url();
  const launch=page.getByRole('button',{name:'Turn on two-step verification'});
  await launch.click();
  const setup=page.getByRole('dialog',{name:'Enable two-step verification'});
  await expect(setup).toBeVisible();
  await expect(page).toHaveURL(originalUrl);
  await setup.getByRole('button',{name:'Continue to MFA setup'}).click();
  await expect(setup.getByRole('img',{name:/scan this QR code/i})).toBeVisible();
  await expect(setup.getByText('JBSWY3DPEHPK3PXP',{exact:true})).toBeVisible();
  await setup.getByLabel('Authenticator code').fill('111111');
  await setup.getByRole('button',{name:'Verify and enable'}).click();
  await expect(setup.getByRole('alert')).toHaveText('Invalid verification code.');
  await setup.getByLabel('Authenticator code').fill('123456');
  await setup.getByRole('button',{name:'Verify and enable'}).click();
  const enrollment = page.getByRole('dialog',{name:'Save your recovery codes'});
  await expect(enrollment).toContainText('fixture-enrollment-recovery');
  await enrollment.getByRole('button',{name:'Done'}).click();
  await expect(page).toHaveURL(originalUrl);
  await expect(page.getByTestId('totp-status')).toHaveText('Enabled');
  await expect(enrollment).toHaveCount(0);
  await expect(page.getByText('JBSWY3DPEHPK3PXP',{exact:true})).toHaveCount(0);
  expect(await page.evaluate(() => JSON.stringify(localStorage) + JSON.stringify(sessionStorage))).not.toMatch(/JBSWY3DPEHPK3PXP|fixture-enrollment-recovery/);
  expect(enrollments).toBe(1);
  expect(attempts).toEqual([{code:'111111'},{code:'123456'}]);
  expect(writes).toEqual([{code:'123456'},{action:'disable',code:'654321'},{action:'enable'}]);
});

test('mobile Testing account MFA setup cancels without navigation or activation',async({page,context})=>{
  await page.setViewportSize({width:390,height:844});
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const user={id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'};
  await page.route('**/api/dashboard/testing**',route=>route.fulfill({json:{user,memberships:[],projects:[],capabilities:{}}}));
  await page.route('**/api/dashboard/account**',route=>route.fulfill({json:{user,capabilities:{},session_page:{sessions:[],has_more:false,next_page:null}}}));
  await page.route('**/api/account/authenticator',route=>route.fulfill({json:{enabled:false,can_enable:true,can_disable:false}}));
  let starts=0,completions=0;
  await page.route('**/api/auth/mfa/settings',route=>{starts++;return route.fulfill({json:{success:true}});});
  await page.route('**/api/auth/mfa/enroll',route=>route.fulfill({json:{uri:'otpauth://totp/Fixture?secret=JBSWY3DPEHPK3PXP',secret:'JBSWY3DPEHPK3PXP'}}));
  await page.route('**/api/auth/mfa/complete',route=>{completions++;return route.fulfill({status:400,json:{}});});
  await page.goto('/dashboard?mode=testing&section=account');
  const original=page.url(), launch=page.getByRole('button',{name:'Turn on two-step verification'});
  await launch.click();
  const setup=page.getByRole('dialog',{name:'Enable two-step verification'});
  await expect(setup).toBeVisible();
  const box=await setup.boundingBox();
  expect(box && box.x>=0 && box.x+box.width<=390 && box.height<844).toBeTruthy();
  await setup.getByRole('button',{name:'Cancel'}).click();
  await expect(setup).toHaveCount(0);
  await expect(launch).toBeFocused();
  expect(starts).toBe(0);
  await launch.click();
  await setup.getByRole('button',{name:'Continue to MFA setup'}).click();
  await expect(setup.getByRole('img',{name:/scan this QR code/i})).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(setup).toHaveCount(0);
  await expect(launch).toBeFocused();
  await expect(page).toHaveURL(original);
  await expect(page.getByTestId('totp-status')).toHaveText('Disabled');
  await expect(page.getByText('JBSWY3DPEHPK3PXP',{exact:true})).toHaveCount(0);
  expect(starts).toBe(1);
  expect(completions).toBe(0);
});

test('authenticator routes reject anonymous access and cross-origin rotation', async ({request}) => {
  const read = await request.get('/api/account/authenticator');
  expect(read.status()).toBe(401);
  expect(read.headers()['cache-control']).toContain('no-store');
  const write = await request.post('/api/account/authenticator/recovery-codes', {
    headers:{origin:'https://unrelated.example'},data:{code:'123456'},
  });
  expect(write.status()).toBe(403);
  expect(write.headers()['cache-control']).toContain('no-store');
});

test('live scoped event keys advertise only available permissions and send the exact selection', async ({page,context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const keyId='77777777-7777-7777-7777-777777777777';
  const secret='whrks_'+'a'.repeat(16)+'_'+'b'.repeat(43);
  const writes: unknown[]=[];
  let keys: Record<string,unknown>[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request(), url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON(); writes.push(body);
      keys=[{id:keyId,name:body.name,masked_key:'whrks_…1234',scopes:body.scopes,is_active:true,expires_at:'2099-01-01T00:00:00Z',revoked_at:null}];
      return route.fulfill({status:201,json:{id:keyId,key:secret}});
    }
    if(url.searchParams.get('section')==='security') return route.fulfill({json:{
      keys,canManage:true,create:true,catalog:{version:1,scoped_issuance_available:true,scopes:[
        {id:'events:write',description:'Send events',available:true},
        {id:'events:read',description:'Read events',available:true},
        {id:'events:replay',description:'Replay',available:false}, // backend does not advertise it
      ]},
    }});
    if(url.searchParams.has('section')) return route.fulfill({json:{usage:{allowance:{effective_plan:'free',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},capabilities:{},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/API Keys/}).click();
  await page.getByRole('button',{name:'Create API Key',exact:true}).click();
  await page.getByLabel('Key Name').fill('Event-only');
  await expect(page.getByRole('button',{name:'Generate Secret Key'})).toBeDisabled();
  await page.getByRole('button',{name:/Permissions \(Scopes\) Select permissions/}).click();
  await expect(page.getByRole('checkbox',{name:/events:replay/})).toBeDisabled();
  await page.getByRole('checkbox',{name:/events:write/}).check();
  await page.getByRole('checkbox',{name:/events:read/}).check();
  await expect(page.getByRole('checkbox',{name:/Full project access/})).not.toBeChecked();
  await page.getByRole('button',{name:'Done',exact:true}).click();
  await page.getByRole('button',{name:'Generate Secret Key'}).click();
  await expect(page.getByTestId('one-time-api-key')).toHaveText(secret);
  expect(writes).toEqual([{key_action:'create',project_id:projectId,name:'Event-only',expires_days:90,scopes:['events:read','events:write']}]);
  await expect(page.getByRole('button',{name:'Rotate',exact:true})).toBeEnabled();
  expect(await page.evaluate(()=>JSON.stringify(localStorage))).not.toContain(secret);
});

test('live project key catalog v2 selects all thirteen advertised permissions', async ({page,context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const keyId='77777777-7777-7777-7777-777777777777';
  const secret='whrks_'+'a'.repeat(16)+'_'+'b'.repeat(43);
  const writes: unknown[]=[];
  const allScopes=['alerts:read','alerts:write','destinations:read','destinations:write',
    'events:read','events:replay','events:write','metrics:read','routes:read','routes:write',
    'sources:read','sources:write','usage:read'];
  let keys: Record<string,unknown>[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request(), url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON(); writes.push(body);
      keys=[{id:keyId,name:body.name,masked_key:'whrks_…1234',scopes:body.scopes,is_active:true,expires_at:'2099-01-01T00:00:00Z',revoked_at:null}];
      return route.fulfill({status:201,json:{id:keyId,key:secret}});
    }
    if(url.searchParams.get('section')==='security') return route.fulfill({json:{
      keys,canManage:true,create:true,catalog:{version:2,scoped_issuance_available:true,scopes:[
        ...allScopes.map(id=>({id,description:id,available:true})),
        {id:'secrets:rotate',description:'Unknown staged grant',available:true},
      ]},
    }});
    if(url.searchParams.has('section')) return route.fulfill({json:{usage:{allowance:{effective_plan:'free',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},capabilities:{},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/API Keys/}).click();
  await page.getByRole('button',{name:'Create API Key',exact:true}).click();
  await page.getByLabel('Key Name').fill('Full explicit project scopes');
  await expect(page.getByRole('button',{name:'Generate Secret Key'})).toBeDisabled();
  await page.getByRole('button',{name:/Permissions \(Scopes\) Select permissions/}).click();
  await expect(page.getByRole('checkbox',{name:/secrets:rotate/})).toBeDisabled();
  for(const scope of allScopes) await page.getByRole('checkbox',{name:new RegExp(scope)}).check();
  await expect(page.getByRole('checkbox',{name:/Full project access/})).not.toBeChecked();
  await page.getByRole('button',{name:'Done',exact:true}).click();
  await page.getByRole('button',{name:'Generate Secret Key'}).click();
  await expect(page.getByTestId('one-time-api-key')).toHaveText(secret);
  expect(writes).toEqual([{key_action:'create',project_id:projectId,name:'Full explicit project scopes',expires_days:90,scopes:allScopes}]);
  await expect(page.getByRole('button',{name:'Rotate',exact:true})).toBeEnabled();
  expect(await page.evaluate(()=>JSON.stringify(localStorage))).not.toContain(secret);
});

test('delivery throughput uses all four exact ranges with real stacked outcomes', async ({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const windows = {'1h':[600,6],'24h':[14400,6],'7d':[86400,7],'30d':[432000,6]} as const;
  const requested:string[]=[];
  let denyLong=false;
  await page.route('**/api/dashboard/live**',async route=>{
    const url=new URL(route.request().url());
    const section=url.searchParams.get('section');
    if(section==='throughput'){
      const window=url.searchParams.get('window') as keyof typeof windows;
      expect(url.searchParams.get('project')).toBe(projectId);
      requested.push(window);
      if(window==='30d'&&denyLong)return route.fulfill({status:403,json:{detail:'This time range is unavailable on your current plan.'}});
      const [seconds,size]=windows[window];
      const end=Date.parse('2026-12-17T12:00:00Z'), start=end-seconds*1000*size;
      return route.fulfill({json:{project:projectId,window,start:new Date(start).toISOString(),end:new Date(end).toISOString(),
        buckets:Array.from({length:size},(_,i)=>({start:new Date(start+i*seconds*1000).toISOString(),delivered:i+1,retried:i+10,failed:i+20}))}});
    }
    if(section)return route.fulfill({json:{usage:{allowance:{effective_plan:'team'}},metrics:null}});
    return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard');
  const card=page.getByRole('heading',{name:'Delivery Throughput & Retry Outcomes'}).locator('../..').locator('..');
  for(const [range,expected] of [['24h',6],['1h',6],['7d',7],['30d',6]] as const){
    await card.getByRole('button',{name:range,exact:true}).click();
    await expect(card.getByRole('button',{name:range,exact:true})).toHaveAttribute('aria-pressed','true');
    await expect.poll(()=>requested.at(-1)).toBe(range);
    await expect(card.locator('[title^="Retried:"]')).toHaveCount(expected);
    await expect(card.getByTitle('Retried: 10',{exact:true})).toBeVisible();
  }
  await card.getByRole('button',{name:'1h',exact:true}).click();
  await expect.poll(()=>requested.at(-1)).toBe('1h');
  denyLong=true;
  await card.getByRole('button',{name:'30d',exact:true}).click();
  await expect(card.getByText('This time range is unavailable on your current plan.')).toBeVisible();
  await expect(card.locator('[title^="Retried:"]')).toHaveCount(0);
  const before=requested.length;
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByText('Testing is unavailable for this workspace.')).toBeVisible();
  await expect(page.getByRole('heading',{name:'Delivery Throughput & Retry Outcomes'})).toHaveCount(0);
  await expect(page.getByText('Checkout Core',{exact:true})).toHaveCount(0);
  expect(requested.length).toBe(before);
});




test('signed-in Testing saves projects and simulations via scoped APIs without touching Production', async ({ page, context }) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await page.setViewportSize({width:1366,height:768});
  const testingId = '44444444-4444-4444-4444-444444444444';
  const receiptId = '55555555-5555-5555-5555-555555555555';
  const writes: unknown[] = [];
  const productionWrites: string[] = [];
  let productionReadsWhileTesting = 0;
  let testingMode = true;
  let name = '';
  let simulated = false;
  const testingInventory = () => ({
    id: testingId, account_id: workspaceId, name, environment: 'testing', is_active: true,
    role: 'owner', updated_at: '2026-01-01T12:00:00Z',
  });
  const at = Date.now();
  const receipt = {
    id: receiptId, status: 'simulated', submitted_at: new Date(at).toISOString(),
    expires_at: new Date(at + 48 * 60 * 60 * 1000).toISOString(),
  };
  await context.route('**/api/dashboard/live**', route => {
    if (route.request().method() !== 'GET') productionWrites.push(route.request().method());
    if (testingMode) productionReadsWhileTesting++;
    if (new URL(route.request().url()).searchParams.has('section')) return route.fulfill({json:{}});
    return route.fulfill({json:{
      user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},
      capabilities:{},
      memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],
      projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',
        name:'Production only',slug:'production-only',environment:'production',role:'owner',is_active:true}],
    }});
  });
  await context.route('**/api/dashboard/testing**', route => {
    const request = route.request();
    if (request.method() === 'GET') {
      const query = new URL(request.url()).searchParams;
      if(query.get('section')==='workspaces') return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[],capabilities:{}}});
      expect(query.get('workspace')).toBe(workspaceId);
      if (query.get('section') === 'simulations') {
        expect(query.get('project')).toBe(testingId);
        return route.fulfill({json:{results:simulated ? [receipt] : [],next_after:null}});
      }
      return route.fulfill({json:{projects:name ? [testingInventory()] : [],limit:1}});
    }
    const body = request.postDataJSON();
    expect(body.workspace_id).toBe(workspaceId);
    writes.push(body);
    if (body.action === 'create_project' || body.action === 'rename_project') {
      name = body.name;
      return route.fulfill({status:body.action === 'create_project' ? 201 : 200,json:testingInventory()});
    }
    expect(body.project_id).toBe(testingId);
    if (body.action === 'simulate') {
      simulated = true;
      return route.fulfill({status:201,json:receipt});
    }
    name = '';
    simulated = false;
    return route.fulfill({status:204});
  });
  await page.goto('/dashboard?mode=testing&section=projects');
  await expect(page.getByText('No Testing projects yet.')).toBeVisible();
  await expect(page.getByText('Checkout Core',{exact:true})).toHaveCount(0);
  await page.getByLabel('Project name',{exact:true}).fill('Real Testing project');
  await page.getByRole('button',{name:'New Project',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Workspace Projects (1 / 1)'})).toBeVisible();
  await expect(page.getByRole('button',{name:'New Project',exact:true})).toBeDisabled();
  const rename = page.getByRole('button',{name:'Rename Real Testing project'});
  await expect(rename).toBeVisible();
  await rename.click();
  await page.getByLabel('Project name',{exact:true}).fill('Saved Testing project');
  await page.getByRole('button',{name:'Save name'}).click();
  await expect(page.getByRole('button',{name:'Rename Saved Testing project'})).toBeVisible();
  await page.getByRole('button',{name:'Send Test Event',exact:true}).click();
  await page.getByRole('button',{name:'Record simulation'}).click();
  await expect(page.getByText('Simulation recorded. No webhook was sent.')).toBeVisible();
  await expect(page.getByText(receiptId,{exact:true})).toBeVisible();
  await page.reload();
  await expect(page.getByText(receiptId,{exact:true})).toBeVisible();
  await page.locator('nav').getByRole('button',{name:/^Inbound Sources/}).click();
  await expect(page.getByText('This feature is unavailable in Testing.')).toBeVisible();
  await expect(page.getByRole('button',{name:'New Source',exact:true})).toHaveCount(0);
  testingMode=false;
  await page.locator('aside').getByRole('button',{name:'Production',exact:true}).click();
  await page.locator('nav').getByRole('button',{name:/^Projects/}).click();
  await expect(page.getByRole('heading',{name:'Production only',exact:true})).toBeVisible();
  await expect(page.getByText('Saved Testing project',{exact:true})).toHaveCount(0);
  testingMode=true;
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await page.getByRole('button',{name:'Delete Saved Testing project'}).click();
  await page.getByLabel('Type the Testing project name to delete').fill('Saved Testing project');
  await page.getByRole('button',{name:'Confirm deletion'}).click();
  await expect(page.getByText('No Testing projects yet.')).toBeVisible();
  expect(writes).toHaveLength(4);
  expect(productionWrites).toEqual([]);
  expect(productionReadsWhileTesting).toBe(0);
  expect(await page.evaluate(()=>Object.keys(localStorage).filter(key=>key.startsWith('hookstride.dashboard.preview.v2:Testing:')))).toEqual([]);
});

test('signed-in Test mode restores only a verified Testing selection and ignores old preview storage',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const first='44444444-4444-4444-4444-444444444444', second='55555555-5555-5555-5555-555555555555';
  const projects=[{id:first,name:'Testing A'},{id:second,name:'Testing B'}].map(p=>({...p,account_id:workspaceId,environment:'testing',is_active:true,role:'owner',updated_at:'2026-12-21T00:00:00Z'}));
  const reads:string[]=[];
  let unavailable=false;
  await context.route('**/api/dashboard/live**',route=>{
    reads.push(route.request().url());
    return route.fulfill({status:503,json:{detail:'Production intentionally unavailable'}});
  });
  await context.route('**/api/dashboard/testing**',route=>{
    const query=new URL(route.request().url()).searchParams;
    if(query.get('section')==='workspaces')return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},memberships:[{account_id:workspaceId,account_name:'Real QA Workspace',role:'owner'}],projects:[],capabilities:{}}});
    expect(query.get('workspace')).toBe(workspaceId);
    if(unavailable)return route.fulfill({status:503,json:{detail:'Unavailable'}});
    if(query.get('section')==='simulations')return route.fulfill({json:{results:[],next_after:null}});
    return route.fulfill({json:{projects,limit:1}});
  });
  await page.goto('/dashboard?mode=testing&section=projects');
  await expect(page.getByTestId('sidebar-workspace-name')).toHaveText('Real QA Workspace');
  await expect(page.getByRole('heading',{name:'Workspace Projects (2 / 1)'})).toBeVisible();
  await expect(page.getByRole('button',{name:'New Project',exact:true})).toBeDisabled();
  const selector=page.locator('aside select');
  await expect(selector).toHaveValue(first);
  await selector.selectOption(second);
  await expect(selector).toHaveValue(second);
  await page.evaluate(()=>localStorage.setItem('hookstride.dashboard.preview.v2:Testing:projects',JSON.stringify([{id:'proj_checkout_prod',name:'Fake Preview Data'}])));
  await page.reload();
  await expect(selector).toHaveValue(second);
  await expect(page.getByText('Fake Preview Data',{exact:true})).toHaveCount(0);
  await expect(page.getByText('Checkout Core',{exact:true})).toHaveCount(0);
  unavailable=true;
  await page.reload();
  await expect(page.getByText('Testing is unavailable for this workspace.')).toBeVisible();
  await expect(page.getByRole('button',{name:'New Project',exact:true})).toHaveCount(0);
  await expect(page.getByText('Fake Preview Data',{exact:true})).toHaveCount(0);
  await page.locator('nav').getByRole('button',{name:/^Destinations/}).click();
  await expect(page.getByText('Testing is unavailable for this workspace.')).toBeVisible();
  await expect(page.getByText('Primary Order Fulfillment',{exact:true})).toHaveCount(0);
  expect(reads).toEqual([]);
});

test('uncertain Testing simulation retries the same request after reload',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const testingId='44444444-4444-4444-4444-444444444444';
  const time=Date.now(),receipt={id:'55555555-5555-5555-5555-555555555555',status:'simulated',submitted_at:new Date(time).toISOString(),expires_at:new Date(time+48*3600000).toISOString()};
  const attempts:string[]=[];
  let productionCalls=0;
  await context.route('**/api/dashboard/live**',route=>{productionCalls++;return route.fulfill({status:503});});
  await context.route('**/api/dashboard/testing**',route=>{
    const request=route.request(),q=new URL(request.url()).searchParams;
    if(request.method()==='POST'){
      const body=request.postDataJSON();expect(body.project_id).toBe(testingId);attempts.push(body.request_id);
      // Server committed but first response was lost; a new request identity
      // would represent a second simulation instead of a safe retry.
      return attempts.length===1?route.fulfill({status:503,json:{detail:'Uncertain'}}):route.fulfill({status:200,json:receipt});
    }
    if(q.get('section')==='workspaces')return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},memberships:[{account_id:workspaceId,account_name:'Real QA Workspace',role:'owner'}],projects:[],capabilities:{}}});
    if(q.get('section')==='simulations')return route.fulfill({json:{results:attempts.length?[receipt]:[],next_after:null}});
    return route.fulfill({json:{projects:[{id:testingId,name:'Testing',account_id:workspaceId,environment:'testing',role:'owner',is_active:true,updated_at:'2026-12-21T00:00:00Z'}],limit:5}});
  });
  await page.goto('/dashboard?mode=testing&section=test-studio');
  await page.getByRole('button',{name:'Record simulation'}).click();
  await expect(page.getByText('The simulation could not be confirmed. No live delivery was attempted.')).toBeVisible();
  await page.reload();
  await page.getByRole('button',{name:'Record simulation'}).click();
  await expect(page.getByText('Simulation recorded. No webhook was sent.')).toBeVisible();
  expect(attempts).toHaveLength(2);
  expect(attempts[0]).toBe(attempts[1]);
  expect(productionCalls).toBe(0);
});


test('Testing security uses the real account MFA even when Testing project APIs are unavailable', async ({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  let accountReads=0,productionReads=0;
  await page.route('**/api/dashboard/live**',route=>{productionReads++;return route.fulfill({status:503});});
  await page.route('**/api/dashboard/testing**',route=>route.fulfill({status:503}));
  await page.route('**/api/account/authenticator',route=>{accountReads++;return route.fulfill({json:{enabled:true,can_disable:false,can_rotate:false}});});
  await page.goto('/dashboard?mode=testing&section=security');
  await expect(page.getByRole('heading',{name:'Account Security',exact:true})).toBeVisible();
  await expect(page.getByTestId('totp-status')).toHaveText('Enabled');
  await expect(page.getByText('TOTP Authenticator App',{exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'Turn off two-step verification'})).toHaveCount(0);
  expect(accountReads).toBe(1);expect(productionReads).toBe(0);
});

test('delivery security BFF strictly binds Production project and returns only approved posture metadata', async ({request}) => {
  const headers = {Cookie:'hookstride_web_session='+fixtureCookie('whrctl_fixture_delivery_security')};
  const root = '/api/dashboard/live?section=security-posture&project=';
  const valid = await request.get(root+projectId,{headers});
  expect(valid.status()).toBe(200);
  expect(valid.headers()['cache-control']).toContain('no-store');
  const result = await valid.json();
  expect(result).toMatchObject({project_id:projectId,environment:'production',public_destination_policy:'required',
    diagnostic_redaction_policy:'required',runtime_verification:'recent_worker_observation'});
  expect(result).not.toHaveProperty('internal_network');
  for (const [suffix,status] of [[workspaceId,404],[projectId+'&environment=testing',400],[projectId+'&project='+workspaceId,400]] as const) {
    expect((await request.get(root+suffix,{headers})).status()).toBe(status);
  }
  expect((await request.get(root+projectId)).status()).toBe(401);
});

test('mounted security panel distinguishes real worker observation from Testing without toggles', async ({page,context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const user={id:12,email:'fixture@example.invalid'};
  let reads=0;
  await page.route('**/api/dashboard/live**', route => {
    const section=new URL(route.request().url()).searchParams.get('section');
    if (section==='security-posture') {
      reads++;
      return route.fulfill({json:{project_id:projectId,environment:'production',policy_version:1,
        public_destination_policy:'required',diagnostic_redaction_policy:'required',runtime_verification:'recent_worker_observation',
        observed_at:new Date().toISOString()}});
    }
    if(section==='security') return route.fulfill({json:{keys:[],canManage:false,create:false}});
    return route.fulfill({json:{user,memberships:[{account_id:workspaceId,account_name:'Fixture',role:'owner'}],
      projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture',name:'Fixture Project',slug:'fixture',environment:'production',role:'owner',is_active:true}],capabilities:{}}});
  });
  const testingProjectId='55555555-5555-5555-5555-555555555555';
  await page.route('**/api/dashboard/testing**',route=>{
    const url=new URL(route.request().url());
    const updated_at=new Date().toISOString();
    if (url.pathname.endsWith('/resources')) return route.fulfill({json:{
      project_id:testingProjectId,account_id:workspaceId,environment:'testing',providers:['custom'],
      key_scopes:['events:read','events:write'],can_manage:true,can_manage_keys:true,sources:[],destinations:[],routes:[],keys:[],
    }});
    if(url.searchParams.get('section')==='workspaces')return route.fulfill({json:{user,memberships:[
      {account_id:workspaceId,account_name:'Fixture',role:'owner'}],projects:[],capabilities:{}}});
    return route.fulfill({json:{projects:[{id:testingProjectId,account_id:workspaceId,name:'Testing Fixture',
      environment:'testing',role:'owner',is_active:true,updated_at}],limit:5}});
  });
  await page.route('**/api/account/authenticator',route=>route.fulfill({json:{enabled:true}}));
  await page.goto('/dashboard?mode=production&section=security');
  const panel=page.getByTestId('delivery-security-posture');
  await expect(panel).toContainText('Recent ordinary HTTP worker observation');
  await expect(panel).toContainText('not a fleet-wide audit');
  await expect(panel.getByRole('button')).toHaveCount(0);
  await expect(panel.getByText('Required policy',{exact:true})).toHaveCount(2);
  await expect(page.getByTestId('totp-status')).toHaveText('Enabled');
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect(panel).toContainText('Simulation only');
  await expect(panel).not.toContainText('Recent ordinary HTTP worker observation');
  expect(reads).toBe(1);
});

test('Workspace & Team uses scoped writes for role change, removal, and invitation cancellation', async ({page,context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const ownerId='33333333-3333-4333-8333-333333333333';
  const adminId='44444444-4444-4444-8444-444444444444';
  const memberId='55555555-5555-4555-8555-555555555555';
  const inviteId='66666666-6666-4666-8666-666666666666';
  const root='/api/control/workspaces/'+workspaceId;
  let actor='admin';
  let memberRole='developer';
  let invitation=true;
  let member=true;
  let reject=true;
  const writes: unknown[]=[];
  await page.route('**/api/dashboard/live',route=>route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},
    memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:actor}],projects:[],capabilities:{}}}));
  await page.route('**/api/dashboard/testing**',route=>{
    const query=new URL(route.request().url()).searchParams;
    return route.fulfill({json:query.get('section')==='workspaces'?{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:actor}],projects:[],capabilities:{}}:{projects:[],limit:1}});
  });
  await page.route('**/api/control/workspaces/**', route => {
    const req=route.request();
    const path=new URL(req.url()).pathname;
    if (path===root+'/team' && req.method()==='GET') return route.fulfill({json:{
      id:workspaceId,role:actor,canInvite:false,members:[
        {id:ownerId,email:'owner@example.invalid',role:'owner'},
        {id:adminId,email:'admin@example.invalid',role:'admin'},
        ...(member?[{id:memberId,email:'member@example.invalid',role:memberRole}]:[]),
      ],invitations:invitation?[{id:inviteId,email:'pending@example.invalid',role:'developer'}]:[],
    }});
    if (req.method()==='GET' && path===root+'/saml') return route.fulfill({status:404,json:{}});
    const body=req.postDataJSON();
    writes.push({path,method:req.method(),body});
    if (path===root+'/members/'+memberId) {
      if (body.action==='role') {
        if (reject) return route.fulfill({status:403,json:{detail:'Role change denied.'}});
        memberRole=body.role;
      } else if (body.action==='remove') member=false;
      return route.fulfill({json:{updated:true}});
    }
    if (path===root+'/invitations/'+inviteId+'/revoke') {
      invitation=false;
      return route.fulfill({json:{revoked:true}});
    }
    return route.fulfill({status:404,json:{detail:'Unexpected workspace request.'}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/^Workspace & Team/}).click();
  const role=page.getByRole('combobox',{name:'Role for member@example.invalid'});
  const dialog=page.getByRole('dialog',{name:'Remove team member'});
  await expect(role).toHaveValue('Developer');
  await expect(role.getByRole('option',{name:'Admin',exact:true})).toBeDisabled();
  await expect(page.getByRole('combobox',{name:'Role for admin@example.invalid'})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Remove member admin@example.invalid'})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Remove member owner@example.invalid'})).toHaveCount(0);
  await expect(page.getByRole('combobox',{name:'Role for pending@example.invalid'})).toBeDisabled();
  await role.selectOption('Viewer');
  await expect(page.getByText('Role change not confirmed',{exact:true})).toBeVisible();
  await expect(role).toHaveValue('Developer');
  reject=false;
  await role.selectOption('Viewer');
  await expect(role).toHaveValue('Viewer');
  await expect(role).toBeEnabled();
  await page.getByRole('button',{name:'Remove member pending@example.invalid'}).click();
  await expect(dialog.getByRole('heading',{name:'Cancel invitation?'})).toBeVisible();
  await dialog.getByRole('button',{name:'Cancel',exact:true}).click();
  expect(writes).toHaveLength(2);
  await page.getByRole('button',{name:'Remove member pending@example.invalid'}).click();
  await dialog.getByRole('button',{name:'Confirm Removal'}).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('row',{name:/pending@example.invalid/})).toHaveCount(0);
  await page.getByRole('button',{name:'Remove member member@example.invalid'}).click();
  await dialog.getByRole('button',{name:'Confirm Removal'}).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('row',{name:/member@example.invalid/})).toHaveCount(0);
  expect(writes).toEqual([
    {path:root+'/members/'+memberId,method:'POST',body:{action:'role',role:'viewer'}},
    {path:root+'/members/'+memberId,method:'POST',body:{action:'role',role:'viewer'}},
    {path:root+'/invitations/'+inviteId+'/revoke',method:'POST',body:{}},
    {path:root+'/members/'+memberId,method:'POST',body:{action:'remove'}},
  ]);
  actor='owner';
  await page.reload();
  await page.locator('nav').getByRole('button',{name:/^Workspace & Team/}).click();
  await expect(page.getByRole('combobox',{name:'Role for admin@example.invalid'})).toBeEnabled();
  await expect(page.getByRole('button',{name:'Remove member admin@example.invalid'})).toBeEnabled();
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByRole('row',{name:/admin@example.invalid/})).toBeVisible();
  expect(writes).toHaveLength(4);
});

test('workspace member mutations require origin and sign-in at the relay', async ({request}) => {
  for (const suffix of ['/members/'+projectId, '/invitations/'+projectId+'/revoke', '/invitations/'+projectId+'/resend','/owner/transfer']) {
    const path='/api/control/workspaces/'+workspaceId+suffix;
    const data=suffix.startsWith('/members')?{action:'remove'}:{};
    expect((await request.post(path,{headers:{origin:'https://other.example.invalid'},data})).status()).toBe(403);
    expect((await request.post(path,{headers:{origin:'https://127.0.0.1:3213'},data})).status()).toBe(401);
  }
});


test('Workspace lifecycle requires exact name and preserves backend settlement denial', async ({page,context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  let owner=true;
  const writes: unknown[]=[];
  await page.route('**/api/dashboard/live',route=>route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},memberships:owner?[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}]:[],projects:[],capabilities:{}}}));
  await page.route('**/api/control/workspaces/'+workspaceId+'/team',route=>route.fulfill({json:{id:workspaceId, role:'owner',canInvite:false,members:[],invitations:[]}}));
  await page.route('**/api/workspaces/'+workspaceId,route=>{
    writes.push(route.request().postDataJSON());
    return route.fulfill({status:400,json:{detail:'Resolve pending payments, refunds or delivery allocations first.'}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/^Workspace & Team/}).click();
  await page.getByRole('button',{name:'Delete workspace',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'Delete workspace',exact:true});
  const confirm=dialog.getByRole('button',{name:'Confirm workspace deletion'});
  await expect(confirm).toBeDisabled();
  await dialog.getByRole('textbox').fill('Fixture Workspace ');
  await expect(confirm).toBeDisabled();
  await dialog.getByRole('textbox').fill('Fixture Workspace');
  await confirm.click();
  await expect(dialog.getByRole('alert')).toHaveText('Resolve pending payments, refunds or delivery allocations first.');
  expect(writes).toEqual([{confirmation_name:'Fixture Workspace'}]);
  await dialog.getByRole('button',{name:'Cancel'}).click();
  owner=false;await page.reload();
  await page.locator('nav').getByRole('button',{name:/^Workspace & Team/}).click();
  await expect(page.getByRole('button',{name:'Create workspace',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'Delete workspace',exact:true})).toHaveCount(0);
  await page.route('**/api/control/workspaces',route=>{
    writes.push(route.request().postDataJSON());
    if(writes.length===2)return route.fulfill({status:503,json:{detail:'Unconfirmed request.'}});
    owner=true;return route.fulfill({status:201,json:{account_id:workspaceId,project_id:projectId}});
  });
  await page.getByLabel('New workspace name').fill('Fixture Workspace');
  await page.getByRole('button',{name:'Create workspace',exact:true}).click();
  await expect(page.getByRole('alert').filter({hasText:'Unconfirmed request.'})).toBeVisible();
  await page.getByRole('button',{name:'Create workspace',exact:true}).click();
  await expect(page.getByRole('button',{name:'Delete workspace',exact:true})).toBeVisible();
  expect(writes[2]).toEqual(writes[1]);
});


test('owner transfer uses exact recipient and fresh MFA; resend confirms replacement invite', async ({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const root='/api/control/workspaces/'+workspaceId, member='55555555-5555-4555-8555-555555555555', initial='66666666-6666-4666-8666-666666666666', renewed='77777777-7777-4777-8777-777777777777';
  let invitation=initial;const writes:unknown[]=[];
  await page.route('**/api/dashboard/live',route=>route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[],capabilities:{}}}));
  await page.route('**/api/control/workspaces/**',route=>{
    const req=route.request(),path=new URL(req.url()).pathname;
    if(path===root+'/team')return route.fulfill({json:{id:workspaceId,role:'owner',canInvite:true,members:[{id:member,email:'recipient@example.invalid',role:'viewer'}],invitations:[{id:invitation,email:'pending@example.invalid',role:'viewer'}]}});
    if(req.method()!=='POST')return route.fulfill({status:404,json:{}});
    writes.push({path,body:req.postDataJSON()});
    if(path===root+'/invitations/'+initial+'/resend'){invitation=renewed;return route.fulfill({status:201,json:{id:renewed,sent:true}});}
    if(path===root+'/owner/transfer')return route.fulfill({status:400,json:{detail:'The new owner must enable an authenticator before transfer.'}});
    return route.fulfill({status:404,json:{}});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/^Workspace & Team/}).click();
  await page.getByRole('button',{name:'Resend',exact:true}).click();
  await expect(page.getByText('Invitation resent',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Transfer ownership',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'Transfer workspace ownership'});
  const submit=dialog.getByRole('button',{name:'Confirm transfer'});
  await dialog.getByLabel(/recipient email/).fill('wrong@example.invalid');
  await dialog.getByLabel('Authenticator or recovery code').fill('123456');
  await expect(submit).toBeDisabled();
  await dialog.getByLabel(/recipient email/).fill('recipient@example.invalid');
  await submit.click();
  await expect(dialog.getByRole('alert')).toHaveText('The new owner must enable an authenticator before transfer.');
  await expect(dialog.getByLabel('Authenticator or recovery code')).toHaveValue('');
  expect(writes).toEqual([{path:root+'/invitations/'+initial+'/resend',body:{}},{path:root+'/owner/transfer',body:{member_id:member,confirm_email:'recipient@example.invalid',code:'123456'}}]);
});
