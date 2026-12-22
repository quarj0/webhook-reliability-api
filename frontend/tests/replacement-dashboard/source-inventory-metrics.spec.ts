import { test, expect } from '@playwright/test';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';
import { sourceMetric, displaySourceMetric, compareSourceMetricsDescending, sourceVerificationDisplay, sourceVerificationScheme } from '../../src/lib/source-inventory-metrics';

test('source observations distinguish verified zero from unknown and sort unknown last', () => {
  expect(sourceMetric(0)).toBe(0);
  expect(sourceMetric(389)).toBe(389);
  for (const invalid of [null, undefined, '0', -1, 0.5, Infinity, NaN, Number.MAX_SAFE_INTEGER+1]) {
    expect(sourceMetric(invalid)).toBeNull();
    expect(displaySourceMetric(invalid)).toBe('—');
  }
  expect(sourceVerificationDisplay('timestamp_hmac_sha256')).toBe('Timestamped HMAC-SHA256');
  expect(sourceVerificationDisplay('standard_webhooks')).toBe('Standard Webhooks signature');
  for (const invalid of [null, 'toString', 'unknown', 'Bearer never-display']) {
    expect(sourceVerificationScheme(invalid)).toBeNull();
    expect(sourceVerificationDisplay(invalid)).toBe('—');
  }
  expect([null, 0, 3, 6, '—', 1].sort(compareSourceMetricsDescending)).toEqual([6,3,1,0,null,'—']);
});

function fixtureCookie() {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789';
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', createHash('sha256').update(secret).digest(), iv);
  const payload = JSON.stringify({version:1,token:'whrctl_fixture_not_a_real_token',expiresAt:Date.now()+60_000*30});
  const encrypted = Buffer.concat([cipher.update(payload, 'utf8'), cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString('base64url');
}


test('live inbound source rows use measured volume and authoritative destination counts', async ({page, context}) => {
  const projectId='11111111-1111-1111-1111-111111111111';
  const workspaceId='22222222-2222-2222-2222-222222222222';
  const measured='33333333-3333-3333-3333-333333333333';
  const zero='44444444-4444-4444-4444-444444444444';
  const unknown='55555555-5555-5555-5555-555555555555';
  const destination='66666666-6666-6666-6666-666666666666';
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await page.route('**/api/dashboard/account?*',route=>route.fulfill({status:503,json:{detail:'Unavailable'}}));
  await page.route('**/api/dashboard/live**', async route=>{
    const query=new URL(route.request().url()).searchParams;
    const section=query.get('section');
    if(section==='sources') return route.fulfill({json:{
      sources:[
        {id:unknown,name:'Unknown intake',provider:'github',routing:'rules',is_active:true,accepted_24h:null,connected_destinations:null,verification_scheme:'unknown',deduplication_enabled:true},
        {id:zero,name:'Zero intake',provider:'github',routing:'rules',is_active:true,accepted_24h:0,connected_destinations:0,verification_scheme:'hmac_sha256',deduplication_enabled:true},
        {id:measured,name:'Measured intake',provider:'github',routing:'rules',is_active:true,accepted_24h:912,connected_destinations:4,verification_scheme:'hmac_sha256',deduplication_enabled:true},
      ],
      routes:[{id:'fixture-route',source:zero,endpoint:destination,event_pattern:'*',is_active:false}],
      capabilities:{}, destinations:[],
    }});
    if(section==='destinations') return route.fulfill({json:{results:[],count:0,hasNext:false,capabilities:{}}});
    if(section==='logs') return route.fulfill({json:{results:[],count:0}});
    if(section) return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{
      user:{id:12,email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},
      capabilities:{create:true,deletion:true},
      memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],
      projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Live project',slug:'live-project',environment:'production',role:'owner',is_active:true}],
    }});
  });
  await page.goto('/dashboard');
  await page.locator('nav').getByRole('button',{name:/^Inbound Sources/}).click();
  const rows=page.getByRole('table').filter({has:page.getByRole('columnheader',{name:'Source & Provider',exact:true})}).locator('tbody tr');
  await expect(rows).toHaveCount(3);
  await expect(rows.nth(0)).toContainText('Measured intake');
  await expect(rows.nth(0)).toContainText('4 destinations');
  await expect(rows.nth(0)).toContainText('HMAC-SHA256');
  await expect(rows.nth(0).getByRole('cell',{name:'912',exact:true})).toBeVisible();
  await expect(rows.nth(1)).toContainText('Zero intake');
  await expect(rows.nth(1)).toContainText('0 destinations');
  await expect(rows.nth(1).getByRole('cell',{name:'0',exact:true})).toBeVisible();
  await expect(rows.nth(2)).toContainText('Unknown intake');
  await expect(rows.nth(2)).toContainText('— destinations');
  await page.locator('main select').filter({has:page.locator('option[value="routes"]')}).selectOption('routes');
  await expect(rows.nth(0)).toContainText('Measured intake');
  await expect(rows.nth(2)).toContainText('Unknown intake');
  await page.getByRole('button',{name:'Cards',exact:true}).click();
  await expect(page.getByText('Configured dedup: ON',{exact:true})).toHaveCount(2);
  await expect(page.getByText('Configured dedup: —',{exact:true})).toHaveCount(1);
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByText('Measured intake',{exact:true})).toHaveCount(0);
});
