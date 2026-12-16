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
