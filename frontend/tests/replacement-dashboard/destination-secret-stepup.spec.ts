import { test, expect } from '@playwright/test';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';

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

for (const method of ["session","totp","email"]) test(`destination ${method} authorization stays inside the dashboard`, async ({page, context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await context.grantPermissions(['clipboard-read','clipboard-write']);
  const destinationId='33333333-3333-3333-3333-333333333333';
  const challenge='44444444-4444-4444-4444-444444444444';
  const revision='2026-01-01T00:00:00Z', secret='whsec_synthetic_stepup';
  const code=method==='totp'?'123456':'12345678';
  const user={id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'};
  const operations:string[]=[];
  await page.route('**/api/dashboard/live**', route=>{
    const req=route.request(), section=new URL(req.url()).searchParams.get('section');
    if(req.method()==='POST'){
      const body=req.postDataJSON();operations.push(body.destination_action);
      expect(body.project_id).toBe(projectId);expect(body.destination_id).toBe(destinationId);
      if(method==='session'){
        expect(body).toEqual({destination_action:'reveal',project_id:projectId,destination_id:destinationId});
        return route.fulfill({json:{id:destinationId,signing_secret:secret}});
      }
      if(body.destination_action==='challenge'){
        expect(body).toEqual({destination_action:'challenge',project_id:projectId,destination_id:destinationId,
          operation:'reveal',expected_updated_at:revision});
        return route.fulfill({status:201,json:{challenge,method,expires_in:300}});
      }
      if(!body.challenge)return route.fulfill({status:403,json:{code:'DESTINATION_REAUTH_REQUIRED',method,detail:'Verify'}});
      expect(body).toEqual({destination_action:'reveal',project_id:projectId,destination_id:destinationId,challenge,code});
      return route.fulfill({json:{id:destinationId,signing_secret:secret}});
    }
    if(section==='destinations')return route.fulfill({json:{results:[{id:destinationId,name:'Signed receiver',url:'https://receiver.example.invalid',transport:'http',signing_protocol:'hookstride_hmac',is_active:true,updated_at:revision,auto_replay_enabled:false,auto_replay_available:false}],count:1,hasNext:false,capabilities:{create:true,edit:true,reveal:true,rotate:true}}});
    if(section)return route.fulfill({json:{allowance:{effective_plan:'free',events_remaining:37}}});
    return route.fulfill({json:{user,memberships:[{account_id:workspaceId,account_name:'Fixture',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture',name:'Fixture Project',slug:'fixture',environment:'production',role:'owner',is_active:true}],capabilities:{}}});
  });
  await page.goto('/dashboard?mode=production&section=destinations');
  const copy=page.getByRole('button',{name:'Copy Signing Secret',exact:true});
  await copy.click();
  const modal=page.getByRole('dialog',{name:'Verify signing-secret action'});
  if(method==='session'){
    await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(secret);
    expect(operations).toEqual(['reveal']);
    await expect(modal).toHaveCount(0);
    await expect(page.getByText(secret,{exact:true})).toHaveCount(0);
    return;
  }
  await expect(modal).toBeVisible();
  expect(operations).toEqual(['reveal']);
  const start=modal.getByRole('button',{name:method==='email'?'Send verification code':'Continue with authenticator'});
  await expect(start).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(modal.getByRole('button',{name:'Cancel'})).toBeFocused();
  await modal.getByRole('button',{name:'Cancel'}).click();
  await expect(modal).toHaveCount(0);
  await copy.click();
  await modal.getByRole('button',{name:method==='email'?'Send verification code':'Continue with authenticator'}).click();
  await expect(modal.getByLabel('Verification code')).toBeFocused();
  await modal.getByLabel('Verification code').fill(code);
  await modal.getByRole('button',{name:'Verify and copy'}).click();
  await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(secret);
  await expect(modal).toHaveCount(0);
  await expect(page.getByText(secret,{exact:true})).toHaveCount(0);
  await expect(page).toHaveURL(/\/dashboard\?/);
  expect(operations).toEqual(['reveal','reveal','challenge','reveal']);
});
