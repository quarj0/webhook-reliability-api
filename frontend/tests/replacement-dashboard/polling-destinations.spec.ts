import {test,expect} from '@playwright/test';
import {createCipheriv,createHash,randomBytes} from 'node:crypto';

const project='11111111-1111-1111-1111-111111111111';
const account='22222222-2222-2222-2222-222222222222';
const destination='33333333-3333-3333-3333-333333333333';
const consumer='44444444-4444-4444-4444-444444444444';
const credential='55555555-5555-5555-5555-555555555555';
const secret='whpc_'+'a'.repeat(64);
const prefix='whpc_aaaaaaaa...aaaa';
function fixtureCookie(){
  const key=process.env.HOOKSTRIDE_SESSION_SECRET||'replacement-dashboard-test-only-session-secret-123456789';
  const iv=randomBytes(12),cipher=createCipheriv('aes-256-gcm',createHash('sha256').update(key).digest(),iv);
  const encrypted=Buffer.concat([cipher.update(JSON.stringify({version:1,token:'whrctl_fixture_not_a_real_token',expiresAt:Date.now()+1_800_000})),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString('base64url');
}

for (const ready of [false, true]) test(ready
  ? 'polling destination creates no HTTP secret and manages consumer credentials'
  : 'missing polling capability blocks creation without claiming a plan restriction',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  let items:Record<string,unknown>[]=[];
  let creds:Record<string,unknown>[]=[];
  const writes:Record<string,unknown>[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON();writes.push(body);
      if(body.destination_action==='create'){
        items=[{id:destination,name:body.name,url:'',transport:'polling',is_active:true,signing_protocol:null,auto_replay_available:false,auto_replay_enabled:false}];
        return route.fulfill({status:201,json:{destination:items[0]}});
      }
      return route.fulfill({status:400,json:{}});
    }
    if(url.searchParams.get('section')==='destinations')return route.fulfill({json:{results:items,count:items.length,page:1,
      hasNext:false,hasPrevious:false,capabilities:{create:true,edit:true,remove:true,rotate:true,test:true,pollingCreate:ready}}});
    if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'free',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:12,email:'fixture@example.invalid'},capabilities:{create:true},
      memberships:[{account_id:account,account_name:'Fixture',role:'owner'}],
      projects:[{id:project,account_id:account,account_name:'Fixture',name:'Project',slug:'project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.route('**/api/dashboard/polling**',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON();writes.push(body);
      creds=[{id:credential,prefix,allow_read:true,allow_ack:true,expires_at:'2099-01-01T00:00:00Z',revoked_at:null}];
      return route.fulfill({status:201,json:{...creds[0],token:secret}});
    }
    if(url.searchParams.get('consumer'))return route.fulfill({json:{results:creds,next_cursor:null}});
    return route.fulfill({json:{group_limit:1,group_count:1,retained_from:'1',next_position:'1',groups:[{id:consumer,name:'default',retained_backlog:'0',lag:'0',oldest_unacknowledged_age_seconds:null,last_fetch_at:null,last_ack_at:null,acknowledged_position:'0',delivered_position:'0',retention_gap:false}]}});
  });
  await page.goto('/dashboard?mode=production&section=destinations');
  if (ready) {
    await page.locator('nav').getByRole('button',{name:'Polling Streams'}).click();
    await expect(page).toHaveURL(/section=polling/);
    await page.getByRole('button',{name:'Register Polling Stream'}).click();
  } else {
    await page.getByRole('button',{name:'Register Destination',exact:true}).click();
  }
  const dialog=page.getByRole('dialog',{name:'Register Outbound Destination'});
  const method=dialog.getByRole('radio',{name:'Polling Stream',exact:true});
  if (ready) await expect(method).toBeChecked();
  else await method.check();
  await expect(dialog.getByLabel('HTTPS Receiver URL')).toHaveCount(0);
  if (!ready) {
    await expect(dialog.getByRole('status')).toContainText('currently unavailable for this project');
    await expect(dialog).not.toContainText('not included on this plan');
    await expect(dialog.locator('button[type=submit]')).toBeDisabled();
    expect(writes).toHaveLength(0);
    return;
  }
  await dialog.getByLabel('Destination Name').fill('Private ERP');
  await dialog.getByRole('button',{name:'Create Destination'}).click();
  await expect(page.getByRole('heading',{name:'Private ERP'})).toBeVisible();
  await expect(page.getByText('Polling Stream',{exact:true})).toBeVisible();
  await context.grantPermissions(['clipboard-read','clipboard-write'],{origin:'http://127.0.0.1:3213'});
  await expect(page.getByTestId('destination-id')).toHaveText(destination);
  await page.getByRole('button',{name:'Copy destination ID for Private ERP'}).click();
  await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(destination);
  expect(writes).toHaveLength(1);
  expect(writes[0]).toEqual({destination_action:'create',project_id:project,name:'Private ERP',transport:'polling'});
  await expect(page.getByTestId('one-time-destination-secret')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Test',exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'Manage Consumers'}).click();
  await expect(page.getByText('1 / 1 consumer groups')).toBeVisible();
  await page.getByRole('button',{name:'Credentials',exact:true}).click();
  await page.getByRole('button',{name:'Issue Consumer Credential'}).click();
  await expect(page.getByText(secret,{exact:true})).toBeVisible();
  expect(writes[1]).toMatchObject({action:'issue',project,destination,consumer,allow_read:true,allow_ack:true,expires_days:90});
  await page.getByRole('button',{name:'Dismiss',exact:true}).click();
  await expect(page.getByText(secret,{exact:true})).toHaveCount(0);
  await expect(page.getByText(prefix,{exact:true})).toBeVisible();
  expect(await page.evaluate(()=>JSON.stringify(localStorage))).not.toContain(secret);
  await page.getByRole("button",{name:"Testing",exact:true}).click();
  await expect(page).toHaveURL(/mode=testing.*section=destinations/);
});
