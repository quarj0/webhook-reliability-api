// Pre-integration dashboard contract, exercised through the actual authenticated route.
import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { test, expect, type Page } from '@playwright/test';

function signedFixtureCookie(token = "whrctl_fixture_not_a_real_token", expiresAt = Date.now() + 30 * 60_000) {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const body = Buffer.concat([cipher.update(JSON.stringify({version:1,token,expiresAt}), "utf8"),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),body]).toString("base64url");
}
test.beforeEach(async ({context}) => {
  await context.addCookies([{name:"hookstride_web_session",value:signedFixtureCookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
});

test("both restored preview routes keep the current sign-in guard", async ({request}) => {
  for (const path of ["/dashboard", "/dashboard-test"]) {
    for (const cookie of ["", "invalid-sealed-cookie", signedFixtureCookie("whrctl_fixture_revoked"), signedFixtureCookie("whrctl_fixture_not_a_real_token", Date.now()-1)]) {
      const result = await request.get(path, {headers:cookie?{Cookie:"hookstride_web_session="+cookie}:{},maxRedirects:0});
      expect([302,303,307,308]).toContain(result.status());
      expect(result.headers().location).toMatch(/\/login$/);
    }
    const result = await request.get(path,{headers:{Cookie:"hookstride_web_session="+signedFixtureCookie()},maxRedirects:0});
    expect(result.status()).toBe(200);
  }
});

test("restored entry initializes team state before rendering every non-live workspace branch", async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/api/dashboard/account?page=1', route => route.fulfill({json:accountFixture()}));
  await mockEmptyProductionInventory(page);
  for (const path of [
    '/dashboard',
    '/dashboard-test',
    '/dashboard?mode=testing&section=workspace',
    '/dashboard?mode=production&section=account',
  ]) {
    await page.goto(path);
    await expect(page.locator('.hs-dashboard main')).toBeVisible();
    await expect(page.locator('nav').getByRole('button', { name: /Workspace & Team/ })).toBeVisible();
  }
  expect(errors).toEqual([]);
});

const screens = [
  ['Overview', 'Delivery Overview & Telemetry'],
  ['Delivery Inspector', 'Delivery Inspector'],
  ['DLQ & Auto-Replay', 'Dead Letter Queue & Auto-Replay Recovery'],
  ['Test Webhook Studio', 'Interactive Test Webhook Studio'],
  ['Inbound Sources', 'Inbound Webhook Sources'],
  ['Destinations', 'Outbound Destinations & Auto-Replay Policies'],
  ['Routing & Transforms', 'Conditional Routing & Payload Transforms'],
  ['Customer Portal', 'Customer-Facing Webhook Portal'],
  ['Alerts & Issues', 'Failure Alerts & Notification Channels'],
  ['Support & Docs', 'AI Troubleshooting & Support'],
  ['Projects', 'Project Management & Provisioning'],
  ['Workspace & Team', 'Workspace Settings & Collaborators'],
  ['API Keys & Security', 'Scoped API Keys, MFA & Platform Security'],
  ['Billing & Quota', 'Billing, Prepaid Credits & Plan Quota'],
  ['Account Settings', 'Personal Account, Email & Deletion'],
] as const;

async function navigate(page: Page, name: string, mobile = false) {
  if (mobile) await page.getByRole('button', { name: 'Open navigation menu' }).click();
  await page.locator('nav').getByRole('button', { name: new RegExp('^' + name.replace(/[.*+?^$\{\}()|[\]\\]/g, '\\$&')) }).click();
}

async function assertCardSpacing(page: Page) {
  const failures = await page.locator('.hs-dashboard main').evaluate(main => {
    const groups = [...main.querySelectorAll<HTMLElement>('div')];
    const failures: string[] = [];
    for (const group of groups) {
      const cards = [...group.children].filter((child): child is HTMLElement =>
        child instanceof HTMLElement && child.className.includes('rounded-xl') && child.className.includes('border') &&
        child.getBoundingClientRect().width > 0 && child.getBoundingClientRect().height > 0);
      for (let i = 0; i < cards.length; i++) {
        for (let j = i + 1; j < cards.length; j++) {
          const a = cards[i].getBoundingClientRect();
          const b = cards[j].getBoundingClientRect();
          const horizontalOverlap = Math.min(a.right,b.right)-Math.max(a.left,b.left);
          const verticalOverlap = Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top);
          const gap = horizontalOverlap > 1
            ? Math.max(b.top-a.bottom,a.top-b.bottom)
            : verticalOverlap > 1 ? Math.max(b.left-a.right,a.left-b.right) : Infinity;
          if (gap < 12) failures.push((cards[i].textContent || '').slice(0, 40) + ' gap=' + gap);
        }
      }
    }
    return failures;
  });
  expect(failures).toEqual([]);
}

async function assertThemeAndViewport(page: Page, colorScheme: 'dark' | 'light') {
  await expect(page.locator('html')).toHaveAttribute('data-theme', colorScheme);
  const colors = await page.locator('.hs-dashboard').evaluate(root => {
    const style = getComputedStyle(root);
    const main = root.querySelector('main')!;
    const regions = [...main.querySelectorAll<HTMLElement>('table')].map(table => ({
      width: table.scrollWidth,
      parentWidth: table.parentElement!.clientWidth,
      overflowX: getComputedStyle(table.parentElement!).overflowX,
    }));
    return {
      background: style.backgroundColor,
      foreground: style.color,
      scheme: style.colorScheme,
      overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      regions,
    };
  });
  expect(colors.background).toBe(colorScheme === 'light' ? 'rgb(247, 247, 249)' : 'rgb(9, 9, 11)');
  expect(colors.scheme).toBe(colorScheme);
  expect(colors.foreground).not.toBe(colors.background);
  expect(colors.overflow).toBeLessThanOrEqual(1);
  for (const region of colors.regions) {
    if (region.width > region.parentWidth + 1) {
      expect(['auto', 'scroll']).toContain(region.overflowX);
    }
  }
}

for (const colorScheme of ['dark','light'] as const)
for (const [name, viewport, mobile] of [
  ['desktop', {width:1366,height:768}, false],
  ['mobile', {width:390,height:844}, true],
  ['compact mobile', {width:320,height:740}, true],
] as const) {
  test(name + ' ' + colorScheme + ': every screen renders with separated cards and no legacy API requests', async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ colorScheme });
    const legacyRequests: string[] = [];
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/api/**', async route => {
      legacyRequests.push(route.request().url());
      await route.abort();
    });
    await page.route('**/api/dashboard/account?page=1', route => route.fulfill({json:accountFixture()}));
    await page.route('**/api/dashboard/live', route => route.fulfill({json:{user:accountFixture().user,projects:[],memberships:[]}}));
    await page.route('**/api/dashboard/testing?section=workspaces', route => {
      expect(route.request().method()).toBe('GET');
      return route.fulfill({json:{user:accountFixture().user,projects:[],memberships:[],capabilities:{}}});
    });
    await page.route('**/api/account/authenticator', route => {
      expect(route.request().method()).toBe('GET');
      return route.fulfill({json:{enabled:false,can_enable:true}});
    });
    await page.goto('/dashboard?mode=testing&section=overview');
    await expect(page.locator('.hs-dashboard')).toBeVisible();
    for (const [nav, heading] of screens) {
      await navigate(page, nav, mobile);
      await expect(page.getByRole('heading', { name: heading, exact:true })).toBeVisible();
      await assertCardSpacing(page);
      await assertThemeAndViewport(page, colorScheme);
    }
    expect(legacyRequests).toEqual([]);
    expect(errors).toEqual([]);
  });
}

const emptyWorkspaceId = '22222222-2222-4222-8222-222222222222';
async function mockEmptyProductionInventory(
  page: Page, user = () => accountFixture().user, accountName = 'Fixture Workspace',
) {
  await page.route('**/api/dashboard/live',route=>{
    expect(route.request().method()).toBe('GET');
    return route.fulfill({json:{user:user(),projects:[],
      memberships:[{account_id:emptyWorkspaceId,account_name:accountName,role:'owner',can_create_project:true}],
      capabilities:{create:true,deletion:true}}});
  });
  await page.route('**/api/control/workspaces/'+emptyWorkspaceId+'/team',route=>{
    expect(route.request().method()).toBe('GET');
    return route.fulfill({json:{id:emptyWorkspaceId,role:'owner',canInvite:true,members:[
      {id:'33333333-3333-4333-8333-333333333333',email:user().email,role:'owner'}
    ],invitations:[]}});
  });
}

test('testing resources remain isolated by project and environment', async ({ page }) => {
  await page.setViewportSize({width:1366,height:768});
  const requests: string[] = [];
  await page.route('**/api/**', async route => { requests.push(route.request().url()); await route.abort(); });
  await mockEmptyProductionInventory(page);
  // The configured viewer never reads the public provider directory.
  let catalogReads=0;
  await page.route('**/api/public-source-catalog', route=>{
    expect(route.request().method()).toBe('GET');
    expect(route.request().headers()['authorization']).toBeUndefined();
    expect(route.request().headers()['cookie']).toBeUndefined();
    catalogReads++;
    return route.fulfill({json:{sources:[{slug:'stripe',display_name:'Stripe',category:'payments',
      scheme:'hmac',signature_header:'Stripe-Signature'}]}});
  });
  await page.goto('/dashboard-test');
  await navigate(page, 'Inbound Sources');
  await expect(page.getByRole('heading', {name:'Inbound Webhook Sources (4)', exact:true})).toBeVisible();
  const selector = page.locator('aside select').first();
  await selector.selectOption('proj_billing_sync');
  await expect(page.getByRole('heading', {name:'Inbound Webhook Sources (0)', exact:true})).toBeVisible();
  await selector.selectOption('proj_checkout_prod');
  await expect(page.getByRole('heading', {name:'Inbound Webhook Sources (4)', exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByText('Production preview:',{exact:false})).toHaveCount(0);
  await expect(page.getByRole('heading', {name:'Create your first project to start routing webhooks'})).toBeVisible();
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByRole('heading', {name:'Inbound Webhook Sources (4)', exact:true})).toBeVisible();
  await navigate(page,'Test Webhook Studio');
  await page.getByRole('button',{name:'Dispatch Signed Test Event'}).click();
  await expect(page.getByRole('button',{name:'Replay Event',exact:true})).toBeVisible();
  expect(catalogReads).toBe(0);
  expect(requests).toEqual([]);
});

test('scoped API keys are created, revealed once, rotated and revoked; production starts empty', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await mockEmptyProductionInventory(page);
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'API Keys & Security');
  await page.getByRole('button',{name:'Create API Key'}).click();
  const dialog=page.getByRole('dialog',{name:'Create Scoped API Key'});
  await dialog.getByLabel('Key Name').fill('Preview worker');
  await dialog.getByRole('button',{name:/Permissions \(Scopes\)/}).click();
  await dialog.getByRole('textbox',{name:'Search permissions'}).fill('replay');
  await dialog.getByRole('checkbox',{name:/replay:execute/}).check();
  await dialog.getByRole('button',{name:'Done',exact:true}).click();
  await dialog.getByLabel('Expiration',{exact:true}).selectOption('never');
  await dialog.getByRole('button',{name:'Generate Secret Key'}).click();
  const secret=page.getByTestId('one-time-api-key');
  await expect(secret).toHaveText(/^hs_test_[0-9a-f]{48}$/);
  const original=await secret.textContent();
  await page.getByRole('button',{name:'Dismiss secret banner'}).click();
  await expect(secret).toHaveCount(0);
  const row=page.getByRole('row').filter({hasText:'Preview worker'});
  await expect(row).toContainText('replay:execute');
  await expect(row).toContainText('No expiration');
  await row.getByRole('button',{name:'Rotate'}).click();
  await page.getByRole('button',{name:'Confirm Rotation'}).click();
  await expect(secret).not.toHaveText(original!);
  await row.getByRole('button',{name:'Revoke'}).click();
  await page.getByRole('button',{name:'Confirm Revocation'}).click();
  await expect(row).toContainText('Revoked');
  await expect(secret).toHaveCount(0);
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByRole('heading', {name:'Create your first project to start routing webhooks'})).toBeVisible();
  await expect(row).toHaveCount(0);
  await expect(secret).toHaveCount(0);
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(row).toContainText('Revoked');
});

test('connection create edit and delete update scoped routing inventory', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Inbound Sources');
  await page.getByRole('button',{name:'Add Connection'}).click();
  const dialog=page.getByRole('dialog',{name:'Create Connection'});
  await dialog.getByLabel('Source',{exact:true}).selectOption('src_github_deploy');
  await dialog.getByLabel('Destination',{exact:true}).selectOption('ep_02');
  await dialog.getByLabel('Event Filter').fill('push');
  await dialog.getByRole('button',{name:'Save Connection'}).click();
  const row=page.getByRole('row').filter({hasText:'GitHub Release Events'}).filter({hasText:'Ledger & Payout Worker'});
  await expect(row).toContainText('push');
  await row.getByRole('button',{name:'Edit',exact:true}).click();
  const edit=page.getByRole('dialog',{name:'Edit Connection'});
  await edit.getByLabel('Event Filter').fill('release.*');
  await edit.getByRole('button',{name:'Save Connection'}).click();
  await expect(row).toContainText('release.*');
  await row.getByRole('button',{name:'Delete',exact:true}).click();
  await page.getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(row).toHaveCount(0);
});

test('project deletion in Production cannot erase Testing projects, and both persist after reload', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  const workspaceId='22222222-2222-4222-8222-222222222222';
  const projectId='11111111-1111-4111-8111-111111111111';
  const project={id:projectId,name:'Production Only',slug:'production-only',account_id:workspaceId,account_name:'Fixture Workspace',environment:'production',role:'owner',is_active:true};
  let exists=false;
  const writes: Array<{method:string,body:unknown}>=[];
  const unexpected:string[]=[];
  // Backend state persists independently of the preview storage and survives
  // page reloads, just like the current live project API.
  await page.route('**/api/**',route=>{unexpected.push(route.request().url());return route.abort();});
  await page.route('**/api/dashboard/live**',route=>{
    const request=route.request(), query=new URL(request.url()).searchParams;
    if(request.method()==='POST'){
      const body=request.postDataJSON();
      expect(body).toEqual({account_id:workspaceId,name:project.name});
      expect(exists).toBe(false);
      writes.push({method:'POST',body});exists=true;
      return route.fulfill({status:201,json:project});
    }
    if(request.method()==='DELETE'){
      const body=request.postDataJSON();
      expect(body).toEqual({project_id:projectId,confirmation_name:project.name});
      expect(exists).toBe(true);
      writes.push({method:'DELETE',body});exists=false;
      return route.fulfill({status:204,body:''});
    }
    expect(request.method()).toBe('GET');
    if(query.has('section')){
      expect(exists).toBe(true);
      expect(query.get('section')).toBe('billing');
      expect(query.get('project')).toBe(projectId);
      return route.fulfill({json:{allowance:{effective_plan:'team',event_quota:250000,events_used:0,events_remaining:250000}}});
    }
    return route.fulfill({json:{user:accountFixture().user,
      memberships:[{account_id:workspaceId,account_name:project.account_name,role:'owner',can_create_project:true}],
      capabilities:{create:true,deletion:true},projects:exists?[project]:[]}});
  });
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Projects');
  await expect(page.getByRole('heading',{name:'Checkout Core',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Subscription Ledger',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByRole('heading',{name:'No projects created in this workspace'})).toBeVisible();
  await page.getByRole('button',{name:'New Project',exact:true}).click();
  await page.getByPlaceholder('e.g. Checkout Core EU').fill(project.name);
  await page.getByRole('button',{name:'Provision Project'}).click();
  await expect(page.getByRole('heading',{name:project.name,exact:true})).toBeVisible();
  expect(writes).toHaveLength(1);
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByRole('heading',{name:project.name,exact:true})).toHaveCount(0);
  await expect(page.getByRole('heading',{name:'Checkout Core',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByRole('heading',{name:project.name,exact:true})).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading',{name:project.name,exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await page.reload();
  await expect(page.getByRole('heading',{name:'Checkout Core',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Subscription Ledger',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByRole('heading',{name:project.name,exact:true})).toBeVisible();
  await page.getByTitle('Delete Production Only').click();
  const confirmation=page.locator('form').filter({has:page.getByRole('heading',{name:'Delete Project Permanently'})});
  const submit=confirmation.getByRole('button',{name:/delete project/i});
  await confirmation.locator('input').fill(project.slug);
  await expect(submit).toBeDisabled();
  expect(writes).toHaveLength(1);
  await confirmation.locator('input').fill(project.name);
  await submit.click();
  await expect(page.getByRole('heading',{name:'No projects created in this workspace'})).toBeVisible();
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Checkout Core',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Subscription Ledger',exact:true})).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading',{name:'Checkout Core',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByRole('heading',{name:'No projects created in this workspace'})).toBeVisible();
  expect(writes.map(row=>row.method)).toEqual(['POST','DELETE']);
  expect(unexpected).toEqual([]);
  expect(await page.evaluate(()=>JSON.stringify({...localStorage,...sessionStorage}))).not.toContain(projectId);
});

test('project configuration stays isolated across projects and environments after reload', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await mockEmptyProductionInventory(page);
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Routing & Transforms');
  const topic=page.getByLabel('Mapped Topic:');
  const selector=page.locator('aside select').first();
  await topic.fill('checkout.private.topic');
  await selector.selectOption('proj_billing_sync');
  await expect(topic).toHaveValue('billing.invoice.settled');
  await topic.fill('ledger.private.topic');
  await selector.selectOption('proj_checkout_prod');
  await expect(topic).toHaveValue('checkout.private.topic');
  await navigate(page,'Customer Portal');
  await page.getByLabel('Merchant Receiving URL').fill('https://checkout.example.invalid/webhook');
  await selector.selectOption('proj_billing_sync');
  await expect(page.getByLabel('Merchant Receiving URL')).toHaveValue('https://merchant-app.example.com/webhooks');
  await page.reload();
  await navigate(page,'Routing & Transforms');
  await expect(topic).toHaveValue('ledger.private.topic');
  await selector.selectOption('proj_checkout_prod');
  await expect(topic).toHaveValue('checkout.private.topic');
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Create your first project to start routing webhooks'})).toBeVisible();
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(topic).toHaveValue('checkout.private.topic');
  await navigate(page,'Customer Portal');
  await expect(page.getByLabel('Merchant Receiving URL')).toHaveValue('https://checkout.example.invalid/webhook');
});

test('routing evaluates persisted connection filters without dispatch', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Routing & Transforms');
  await page.getByLabel('Routing source',{exact:true}).selectOption('src_stripe_primary');
  await page.getByLabel('Routing event type',{exact:true}).fill('payment_intent.succeeded');
  await expect(page.getByRole('heading',{name:'Routing Rule Preview'}).locator('..').locator('..').getByText('Primary Order Fulfillment',{exact:true})).toBeVisible();
  await page.getByLabel('Routing event type',{exact:true}).fill('nonmatching.event');
  await expect(page.getByText('No matching routes.',{exact:true})).toBeVisible();
});

test('automatic recovery processes failed test delivery only after endpoint recovers', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard-test');
  await navigate(page,'Test Webhook Studio');
  await page.getByLabel('Target Destination').selectOption('ep_01');
  await page.getByLabel('Event Type',{exact:true}).fill('acceptance.recovery');
  await page.getByLabel('Simulated Receiver Response').selectOption('503');
  await page.getByRole('button',{name:'Dispatch Signed Test Event'}).click();
  await expect(page.getByRole('button',{name:'Replay Event',exact:true})).toBeVisible();
  await page.keyboard.press('Escape');
  await navigate(page,'DLQ & Auto-Replay');
  const eventRow=page.getByRole('row').filter({hasText:'acceptance.recovery'});
  await expect(eventRow).toBeVisible();
  await eventRow.getByRole('button',{name:'Replay Now'}).click();
  await expect(eventRow).toBeVisible();
  await navigate(page,'Destinations');
  const recovery=page.getByRole('button',{name:'Simulate Endpoint Recovery'});
  // Primary endpoint is the first destination; other seeded degraded endpoints may also offer recovery.
  await recovery.first().click();
  await navigate(page,'DLQ & Auto-Replay');
  await expect(eventRow).toHaveCount(0);
  await navigate(page,'Delivery Inspector');
  await expect(page.getByRole('row').filter({hasText:'acceptance.recovery'})).toContainText('Delivered');
});

test('free plan does not expose automatic or bulk replay capability', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Billing & Quota');
  await page.getByRole('button',{name:'Switch to Free',exact:true}).click();
  await navigate(page,'Destinations');
  const auto=page.getByRole('button',{name:'Auto-Replay: Flex / Team'});
  await expect(auto.first()).toBeDisabled();
  await navigate(page,'DLQ & Auto-Replay');
  await expect(page.getByRole('button',{name:/Bulk Replay All/})).toBeDisabled();
});

test('conditional routes persist and transform matching payloads', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Routing & Transforms');
  const row=page.getByRole('row').filter({hasText:'Stripe Live Payments'}).filter({hasText:'Primary Order Fulfillment'});
  await row.getByRole('button',{name:'Edit',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'Edit Connection'});
  await dialog.getByText('Advanced conditions & mapping',{exact:true}).click();
  await dialog.getByLabel('Payload conditions (JSON)').fill('[{"path":"data.currency","operator":"equals","value":"USD"}]');
  await dialog.getByLabel('Output mapping (JSON)').fill('{"amount":"data.amount"}');
  await dialog.getByRole('button',{name:'Save Connection'}).click();
  await expect(row).toContainText('1 payload condition(s)');
  await page.reload();
  await navigate(page,'Routing & Transforms');
  await page.getByLabel('Routing source',{exact:true}).selectOption('src_stripe_primary');
  await page.getByLabel('Routing event type',{exact:true}).fill('payment_intent.succeeded');
  await page.getByLabel('Routing payload (JSON)').fill('{"data":{"currency":"EUR","amount":42}}');
  await expect(page.getByText('No matching routes.',{exact:true})).toBeVisible();
  await page.getByLabel('Routing payload (JSON)').fill('{"data":{"currency":"USD","amount":42}}');
  await page.getByText('Transformed payload',{exact:true}).click();
  await expect(page.locator('pre').filter({hasText:'"amount": 42'})).toBeVisible();
});

test('alert channel settings persist and are isolated from production', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Alerts & Issues');
  await page.getByRole('button',{name:'Add Channel'}).click();
  const dialog=page.getByRole('dialog',{name:'Configure notification channel'});
  await dialog.getByLabel('Notification destination').fill('alerts@example.invalid');
  await dialog.getByRole('button',{name:'Save Channel'}).click();
  await expect(page.getByText('alerts@example.invalid',{exact:true})).toBeVisible();
  await page.reload();
  await navigate(page,'Alerts & Issues');
  await expect(page.getByText('alerts@example.invalid',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByText('alerts@example.invalid',{exact:true})).toHaveCount(0);
});
test('support ticket creation persists locally', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Support & Docs',true);
  await page.getByRole('button',{name:'Create Support Ticket'}).click();
  const dialog=page.getByRole('dialog',{name:'Create Support Ticket'});
  await dialog.getByLabel('Subject').fill('Acceptance support issue');
  await dialog.getByLabel('Message').fill('Verify delivery investigation.');
  await dialog.getByRole('button',{name:'Save Ticket'}).click();
  await expect(page.getByText('Acceptance support issue',{exact:true})).toBeVisible();
  await page.reload();
  await navigate(page,'Support & Docs',true);
  await expect(page.getByText('Acceptance support issue',{exact:true})).toBeVisible();
});

test('source and destination edits persist and deletions remove only linked routes', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Inbound Sources');
  await page.getByRole('button',{name:'Edit source Stripe Live Payments',exact:true}).click();
  let editor=page.getByRole('dialog',{name:'Edit source',exact:true});
  await editor.getByLabel('Display name').fill('Stripe renamed');
  await editor.getByRole('button',{name:'Save Changes'}).click();
  await expect(page.getByRole('button',{name:'Edit source Stripe renamed'})).toBeVisible();
  await navigate(page,'Destinations');
  await page.getByRole('button',{name:'Edit destination Primary Order Fulfillment',exact:true}).click();
  editor=page.getByRole('dialog',{name:'Edit destination',exact:true});
  await editor.getByLabel('Display name').fill('Primary renamed');
  await editor.getByLabel('HTTPS receiver URL').fill('https://receiver.example.invalid/orders');
  await editor.getByRole('button',{name:'Save Changes'}).click();
  await expect(page.getByRole('heading',{name:'Primary renamed',exact:true})).toBeVisible();
  await page.reload();
  await navigate(page,'Routing & Transforms');
  const route=page.getByRole('row').filter({hasText:'Stripe renamed'}).filter({hasText:'Primary renamed'});
  await expect(route).toBeVisible();
  await navigate(page,'Destinations');
  await page.getByRole('button',{name:'Delete destination Primary renamed',exact:true}).click();
  await page.getByRole('dialog',{name:'Delete destination',exact:true}).getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(page.getByRole('heading',{name:'Primary renamed',exact:true})).toHaveCount(0);
  await navigate(page,'Routing & Transforms');
  await expect(route).toHaveCount(0);
  await navigate(page,'Inbound Sources');
  await expect(page.getByRole('button',{name:'Edit source Stripe renamed'})).toBeVisible();
  await page.getByRole('button',{name:'Delete source Stripe renamed',exact:true}).click();
  await page.getByRole('dialog',{name:'Delete source',exact:true}).getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(page.getByRole('button',{name:'Edit source Stripe renamed'})).toHaveCount(0);
});

function accountFixture() {
  const public_id = '70ab5928-40d4-4d30-8f20-9f75851fc912';
  return {
    user:{id:public_id,public_id,first_name:'Fixture',last_name:'User',email:'fixture@example.invalid',
      date_joined:'2026-10-01T12:00:00Z',authentication_method:'google'},
    capabilities:{profile:true,emailChange:false,deletion:true},
    session_page:{sessions:[],next_page:null,has_more:false},
  };
}

test('workspace stays separate while the signed-in profile and email follow the account', async ({page}) => {
  const data = {...accountFixture(),session_page:{sessions:[
    {id:"a",device:"Current browser",current:true,ip:null,current_ip:"1.1.1.1",last_active:null},
    {id:"b",device:"Previous browser",current:false,ip:null,current_ip:"8.8.8.8",last_active:null},
  ],next_page:null,has_more:false}};
  data.capabilities.emailChange = true;
  await mockEmptyProductionInventory(page,()=>data.user,'Production organization');
  await page.route('**/api/dashboard/account**', route => {
    if (route.request().method() === 'PATCH') {
      expect(route.request().postDataJSON()).toEqual({full_name:'Testing profile'});
      data.user.first_name = 'Testing';
      data.user.last_name = 'profile';
    }
    return route.fulfill({json:data});
  });
  const challenge = 'a'.repeat(64);
  const email = 'testing-profile@example.invalid';
  await page.route('**/api/account/email-change', route => {
    if (route.request().method() === 'GET') return route.fulfill({json:{pending:null}});
    expect(route.request().postDataJSON()).toEqual({email});
    return route.fulfill({json:{pending_email:email,challenge,expires_at:new Date(Date.now()+300000).toISOString()}});
  });
  await page.route('**/api/account/email-change/confirm', route => {
    const body = route.request().postDataJSON();
    expect(body.challenge).toBe(challenge);
    if (body.code !== '123456') return route.fulfill({status:400,json:{detail:'Invalid code.'}});
    data.user.email = email;
    return route.fulfill({json:{email}});
  });
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Workspace & Team');
  await page.getByLabel('Workspace Name',{exact:true}).fill('Testing organization');
  await page.getByRole('button',{name:'Save',exact:true}).click();
  await navigate(page,'Account Settings');
  await expect(page.getByText('Google OAuth',{exact:true})).toBeVisible();
  await expect(page.getByText(/Current IP: 1\.1\.1\.1/)).toBeVisible();
  await expect(page.getByText(/8\.8\.8\.8|IP: Not recorded/)).toHaveCount(0);
  await page.getByLabel('Full Name',{exact:true}).fill('Testing profile');
  await page.getByRole('button',{name:'Save',exact:true}).click();
  await expect(page.getByLabel('Full Name',{exact:true})).toHaveValue('Testing profile');
  await expect(page.locator('aside')).toContainText('Support');
  await page.getByLabel('New Email Address').fill(email);
  await page.getByRole('button',{name:'Send Verification',exact:true}).click();
  for (const code of ['000000','123456']) {
    await page.getByLabel('Verification code',{exact:true}).fill(code);
    await page.getByRole('button',{name:'Verify & Switch',exact:true}).click();
    if (code === '000000') await expect(page.getByText('Invalid code.')).toBeVisible();
  }
  await expect(page.getByText(email)).toBeVisible();
  await expect(page.locator('aside')).not.toContainText(email);
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByLabel('Full Name',{exact:true})).toHaveValue('Testing profile');
  await navigate(page,'Workspace & Team');
  await expect(page.getByLabel('Workspace Name',{exact:true})).toHaveValue('Production organization');
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByLabel('Workspace Name',{exact:true})).toHaveValue('Testing organization');
  await page.reload();
  await navigate(page,'Account Settings');
  await expect(page.getByLabel('Full Name',{exact:true})).toHaveValue('Testing profile');
  await expect(page.getByText(email)).toBeVisible();
  await expect(page.locator('aside')).not.toContainText(email);
  expect(await page.evaluate(()=>JSON.stringify(localStorage))).not.toContain(email);
});

test('quota usage is shared across projects but not environments', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard?mode=testing&section=overview');
  await page.route('**/api/dashboard/live', route => route.fulfill({json:{user:accountFixture().user,projects:[],memberships:[]}}));
  const usage=page.getByTestId('account-usage');
  await expect(usage).toBeVisible();
  const stream=page.getByRole('heading',{name:'Live Event Stream',exact:true}).locator('..').locator('..');
  await stream.getByRole('button',{name:'Pause',exact:true}).click();
  const before=await usage.innerText();
  await page.locator('aside select').first().selectOption('proj_billing_sync');
  await expect(usage).toHaveText(before);
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByText('Usage data unavailable',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(usage).toHaveText(before);
});

for (const colorScheme of ['dark','light'] as const)
for (const [name, viewport, mobile] of [
  ['desktop', {width:1366,height:768}, false],
  ['mobile', {width:390,height:844}, true],
  ['compact mobile', {width:320,height:740}, true],
] as const) {
  test('production '+name+' '+colorScheme+': all screens render with scoped account and security requests', async ({page}) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ colorScheme });
    const errors:string[]=[];
    const requests:string[]=[];
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/api/**',async route=>{requests.push(route.request().url());await route.abort();});
    await page.route('**/api/dashboard/account?page=1', route => route.fulfill({json:accountFixture()}));
    const workspaceId = '22222222-2222-4222-8222-222222222222';
    const projectId = '11111111-1111-4111-8111-111111111111';
    const workspace = {account_id:workspaceId,account_name:'Fixture Workspace',role:'owner',can_create_project:true};
    const project = {id:projectId,account_id:workspaceId,account_name:workspace.account_name,
      name:'Production acceptance',slug:'production-acceptance',environment:'production',role:'owner',is_active:true,
      report:{synced_at:new Date().toISOString(),events:1456,destinations:2,sources:1,active_keys:0}};
    const allowance = {effective_plan:'team',event_quota:250000,events_used:0,events_remaining:250000};
    const reads = new Map<string,unknown>([
      ['/api/control/projects/'+projectId+'/billing',liveBillingFixture()],
      ['/api/control/projects/'+projectId+'/billing/usd-quote',liveUsdOffers()],
      ['/api/display-currency',{rates:{USD:0.1,EUR:0.09,updatedAt:'2026-12-17T12:00:00Z'}}],
      ['/api/control/projects/'+projectId+'/portal-sessions',{plan:'free',brand:{name:'Hookstride',accent:'#6366f1',logo:'',hostname:'',verified:false},destinations:[]}],
      ['/api/support/ai?history=1&project_id='+projectId,{conversations:[]}],
      ['/api/support/announcements',{announcements:[]}],
      ['/api/control/security/management-tokens?page=1',{tokens:[],has_more:false,next_page:null}],
      ['/api/control/workspaces/'+workspaceId+'/saml',{enabled:false}],
      ...['alerts/activity','alerts/channels','alerts','recovery-alerts','alerts/activity/recent','alerts/issues/mutes']
        .map(path => ['/api/projects/'+projectId+'/'+path, []] as [string,unknown]),
    ]);
    for (const [path,json] of reads) {
      await page.route(url => url.pathname + url.search === path, route => {
        expect(route.request().method()).toBe('GET');
        return route.fulfill({json});
      });
    }
    let provisioned = false;
    let provisionRequests = 0;
    let draftReads = 0;
    await page.route('**/api/projects/'+projectId+'/studio-draft', route => {
      const request = route.request(), headers = request.headers();
      expect(provisioned).toBe(true);
      expect(request.method()).toBe('GET');
      expect(headers['x-hookstride-studio-actor']).toBe(accountFixture().user.public_id);
      expect(headers['x-hookstride-studio-workspace']).toBe(workspaceId);
      expect(headers['x-hookstride-project-environment']).toBe('v1:production');
      expect(headers['x-hookstride-delivery-key']).toBeUndefined();
      draftReads++;
      return route.fulfill({json:{actor:accountFixture().user.public_id,workspace:workspaceId,
        project:projectId,environment:'production',revision:null,draft:null}});
    });
    const scopedReads = new Set<string>();
    await page.route('**/api/dashboard/live**', async route => {
      const request = route.request();
      const url = new URL(request.url());
      const section = url.searchParams.get('section');
      if (request.method()==='POST') {
        expect(section).toBeNull();
        expect(request.postDataJSON()).toEqual({account_id:workspaceId,name:project.name});
        expect(provisioned).toBe(false);
        provisionRequests++;
        provisioned = true;
        return route.fulfill({status:201,json:project});
      }
      expect(request.method()).toBe('GET');
      if (!section) return route.fulfill({json:{user:accountFixture().user,
        memberships:[workspace],capabilities:{create:true,deletion:true},
        projects:provisioned?[project]:[]}});
      expect(provisioned).toBe(true);
      expect(url.searchParams.get('project')).toBe(projectId);
      scopedReads.add(section);
      switch(section) {
        case 'overview':return route.fulfill({json:{usage:{allowance},metrics:null}});
        case 'billing':return route.fulfill({json:{allowance}});
        case 'logs':return route.fulfill({json:{results:[],count:0,hasNext:false,hasPrevious:false}});
        case 'dead-letter':{
          expect([...url.searchParams.keys()].sort()).toEqual(['page','project','queue','section']);
          expect(url.searchParams.get('queue')).toBe('dead-letter');
          expect(url.searchParams.get('page')).toBe('1');
          return route.fulfill({json:{queue:'dead-letter',project:projectId,results:[],count:0,page:1,hasNext:false,hasPrevious:false}});
        }
        case 'destinations':return route.fulfill({json:{results:[],count:0,hasNext:false,hasPrevious:false,capabilities:{}}});
        case 'sources':case 'routing':return route.fulfill({json:{sources:[],routes:[],capabilities:{}}});
        case 'reference-routing':return route.fulfill({json:{sources:[],bindings:[],keys:[],destinations:[],capabilities:{}}});
        case 'replay-capabilities':return route.fulfill({json:{project:projectId,capabilities:{manual_available:true,available:false,max_batch:25}}});
        case 'recovery-settings':return route.fulfill({status:503,json:{detail:'No recovery policy fixture'}});
        case 'throughput':{
          expect(url.searchParams.get('window')).toBe('24h');
          const end = Date.parse('2026-12-17T12:00:00Z'), start = end-24*60*60*1000;
          return route.fulfill({json:{project:projectId,window:'24h',
            start:new Date(start).toISOString(),end:new Date(end).toISOString(),
            buckets:Array.from({length:6},(_,index)=>({start:new Date(start+index*14400000).toISOString(),
              delivered:0,retried:0,failed:0}))}});
        }
        case 'security':return route.fulfill({json:{keys:[],catalog:null,canManage:true,create:false,edit:false,remove:false,inboundMtls:false}});
        case 'security-posture':return route.fulfill({json:{project_id:projectId,environment:'production',policy_version:1,
          public_destination_policy:'required',diagnostic_redaction_policy:'required',runtime_verification:'not_attested',observed_at:null}});
        default:requests.push(request.url());return route.abort();
      }
    });
    await page.route('**/api/dashboard/delivery-stream**', route => {
      expect(route.request().method()).toBe('GET');
      expect(new URL(route.request().url()).searchParams.get('project')).toBe(projectId);
      return route.fulfill({status:204});
    });
    await page.route('**/api/dashboard/routing**', route => {
      expect(route.request().method()).toBe('GET');
      const query = new URL(route.request().url()).searchParams;
      expect(query.get('project')).toBe(projectId);
      expect([...query.keys()].every(key=>['project','page','sourcePage','routePage'].includes(key))).toBe(true);
      return route.fulfill({json:{sources:[],routes:[],destinations:[],page:1,hasNext:false,hasPrevious:false,
        sourcePage:1,routePage:1,sourceHasNext:false,sourceHasPrevious:false,routeHasNext:false,routeHasPrevious:false,
        capabilities:{create:false,edit:false,remove:false,preview:false}}});
    });
    await page.route('**/api/public-source-catalog', route => {
      expect(route.request().method()).toBe('GET');
      return route.fulfill({json:{sources:[{slug:'stripe',display_name:'Stripe',category:'payments',
        scheme:'hmac',signature_header:'Stripe-Signature'}]}});
    });
    await page.route('**/api/control/workspaces/'+workspaceId+'/team', route => {
      expect(route.request().method()).toBe('GET');
      return route.fulfill({json:{id:workspaceId,role:'owner',canInvite:true,
        members:[{id:'33333333-3333-4333-8333-333333333333',email:'fixture@example.invalid',role:'owner',mfaEnabled:false}],invitations:[]}});
    });
    await page.route('**/api/account/authenticator', route => {
      expect(route.request().method()).toBe('GET');
      return route.fulfill({json:{enabled:false,can_enable:true}});
    });
    await page.goto('/dashboard?mode=testing&section=overview');
    if(mobile)await page.getByRole('button',{name:'Open navigation menu'}).click();
    await page.getByRole('button',{name:'Production',exact:true}).click();
    await navigate(page,'Projects',mobile);
    await page.getByRole('button',{name:'New Project',exact:true}).click();
    await page.getByPlaceholder('e.g. Checkout Core EU').fill('Production acceptance');
    await page.getByRole('button',{name:'Provision Project'}).click();
    await expect(page.getByRole('heading',{name:project.name,exact:true})).toBeVisible();
    await expect(page.getByText('Synced (just now)',{exact:true})).toBeVisible();
    await expect(page.getByText('1,456 ev • 2 dest • 1 sources • 0 keys')).toBeVisible();
    expect(provisionRequests).toBe(1);
    for(const [nav,heading] of screens){
      await navigate(page,nav,mobile);
      await expect(page.getByRole('heading',{name:heading,level:1,exact:true})).toBeVisible();
      if (nav === 'API Keys & Security') {
        await expect(page.getByTestId('delivery-security-posture')).toContainText('No recent network safety check is available. Required platform policies still apply.');
      }
      if (nav === 'Workspace & Team') {
        const roster = page.getByRole('region',{name:'Workspace members'});
        await expect(roster).toContainText('fixture@example.invalid');
        await expect(roster).toContainText('All Projects');
        await expect(roster).toContainText('Not Enrolled');
        await expect(roster.getByRole('columnheader')).toHaveText(['Member','Role','Project Access','MFA','Status']);
        await expect(page.getByRole('heading',{name:'Workspace management'})).toHaveCount(1);
        await expect(page.getByRole('button',{name:'Delete workspace',exact:true})).toHaveCount(1);
        expect(await roster.evaluate(el => el.previousElementSibling?.textContent)).toContain('Invite Team Collaborator');
      }
      await assertCardSpacing(page);
      await assertThemeAndViewport(page, colorScheme);
    }
    expect(errors).toEqual([]);
    expect(requests).toEqual([]);
    expect(scopedReads.has('overview')).toBe(true);
    expect(scopedReads.has('dead-letter')).toBe(true);
    expect(scopedReads.has('security')).toBe(true);
    expect(draftReads).toBe(1);
    expect(provisionRequests).toBe(1);
  });
}

test('Production project creation remains disabled without an authorized workspace', async ({page})=>{
  let writes = 0;
  await page.route('**/api/dashboard/live**', route => {
    if(route.request().method()!=='GET') {writes++;return route.abort();}
    return route.fulfill({json:{user:accountFixture().user,memberships:[],projects:[],capabilities:{create:false}}});
  });
  await page.goto('/dashboard?mode=production&section=projects');
  await expect(page.getByRole('heading',{name:'Workspace Projects (0)'})).toBeVisible();
  await expect(page.getByRole('button',{name:'New Project',exact:true})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Create Your First Project'})).toBeDisabled();
  expect(writes).toBe(0);
});

function liveUsdOffers() {
  return {settlement_currency:'GHS',auto_renew:false,rates_attribution_url:'https://www.exchangerate-api.com',offers:[
    {plan_code:'flex',flex_bundles:1,list_amount_minor:500,list_currency:'USD',credits_per_purchase:25000,monthly_event_quota:null},
    {plan_code:'team',flex_bundles:1,list_amount_minor:3500,list_currency:'USD',credits_per_purchase:0,monthly_event_quota:250000},
  ]};
}
function liveBillingFixture() {
  return {plan_quote_verification:true,free_monthly_event_quota:50000,
    subscription:{plan_code:'free',provider:'direct',status:'active',current_period_end:null,flex_credits:0,auto_renew:false},
    workspace_allowance:{allowance_type:'monthly',allowance_window:'calendar_month',effective_plan:'free',event_quota:50000,events_remaining:49990,workspace_monthly_events:10,flex_credits_remaining:null,workspace_events_accepted:10,workspace_go_events_reconciled:0,workspace_go_events_reserved:1000},
    plans:{flex:{amount_major:29.9,currency:'GHS',description:'Verified Flex fixture',billing_kind:'credits',credits_per_purchase:25000,monthly_event_quota:null},
      team:{amount_major:169.9,currency:'GHS',description:'Verified Team fixture',billing_kind:'prepaid',credits_per_purchase:0,monthly_event_quota:250000}},records:[]};
}

test('Production Billing navigates from Overview and reloads the exact verified USD packs through the signed BFF', async ({browser})=>{
  const site='https://127.0.0.1:3215';
  const projectId='11111111-1111-1111-1111-111111111111';
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  try {
    await context.addCookies([{name:'hookstride_web_session',value:signedFixtureCookie('whrctl_billing_usd_owner_fixture_only'),url:site,httpOnly:true}]);
    const page=await context.newPage();
    const finance:string[]=[];
    await page.route('**/api/display-currency',route=>route.fulfill({json:{rates:{USD:0.1,EUR:0.09,updatedAt:'2026-12-17T12:00:00Z'}}}));
    await page.route('**/api/control/projects/**/billing**',route=>{
      const request=route.request();
      expect(request.method()).toBe('GET');
      finance.push(new URL(request.url()).pathname);
      expect(finance.at(-1)).toMatch(new RegExp('^/api/control/projects/'+projectId+'/billing(?:/usd-quote)?$'));
      return route.continue();
    });
    await page.goto(site+'/dashboard?mode=production&section=overview');
    await expect(page.locator('aside')).toContainText('Billing BFF fixture');
    await navigate(page,'Billing & Quota');
    const plans=page.getByRole('region',{name:'Billing plans'});
    await expect(plans.getByRole('article').filter({hasText:'Flex'})).toContainText(/USD\s*5\.00/);
    await expect(plans.getByRole('article').filter({hasText:'Team'})).toContainText(/USD\s*35\.00/);
    await expect(plans).toContainText('25,000 event credits');
    await expect(plans).toContainText('250,000 events / period');
    const history=page.getByRole('region',{name:'Payment history table'});
    await expect(history).toContainText('USD 16.99');
    await expect(history).toContainText('≈ USD 5.90');
    await expect(history).not.toContainText('GHS');
    await expect(page.getByText(/Local dashboard preview|Local billing preview|PREVIEW_FLEX_/)).toHaveCount(0);
    await expect(page.locator('aside')).toContainText('Billing BFF fixture');
    await expect(page.getByRole('button',{name:'Get Flex quote'})).toBeVisible();
    await expect(page.getByRole('button',{name:/confirm.*pay/i})).toHaveCount(0);
    const builder=page.getByRole("region",{name:"Purchase Prepaid Credits of Choice"});
    await expect(builder.getByRole("article")).toHaveCount(0);
    await expect(builder.getByText("Display currency")).toHaveCount(0);
    const input=builder.getByLabel("Custom Credit Amount");
    await builder.getByRole("button",{name:"1,000,000",exact:true}).click();
    await expect(builder).toContainText(/USD\s*62\.00/);
    await input.fill("5001");
    await expect(builder.getByRole("button",{name:"Choose a valid pack"})).toBeDisabled();
    await builder.getByRole("button",{name:"25,000",exact:true}).click();
    await expect(input).toHaveValue("25000");
    await page.route("**/billing/usd-quote",route=>{
      if(route.request().method()!=="POST")return route.fallback();
      const body=route.request().postDataJSON();
      expect(body.flex_bundles).toBe(1);
      const offer=liveUsdOffers().offers.find(o=>o.plan_code===body.plan_code);
      return route.fulfill({json:{...offer,quote_id:projectId,amount_minor:3400,currency:"GHS",
        rates_attribution_url:"https://www.exchangerate-api.com",expires_at:new Date(Date.now()+300000).toISOString()}});
    });
    await builder.getByRole("button",{name:/Purchase 25,000 Credits/}).click();
    const review=page.getByRole("region",{name:"Review checkout quote"});
    await expect(review).toContainText("Flex · 25,000 credits");
    await review.getByRole("button",{name:"Cancel"}).click();
    await plans.getByRole("button",{name:"Upgrade to Team"}).click();
    await expect(review).toContainText("Team · 30 days");
    await input.fill("5001");
    await expect(review).toHaveCount(0);
    const before=finance.length;
    await page.reload();
    await expect(plans).toBeVisible();
    await expect(plans.getByRole('article').filter({hasText:'Flex'})).toContainText(/USD\s*5\.00/);
    await expect.poll(()=>finance.length).toBeGreaterThan(before);
    // A foreign return cannot select or query any project, even with a valid-shaped receipt.
    const foreign='44444444-4444-4444-8444-444444444444';
    await page.goto(site+'/dashboard?mode=production&section=billing&billing_project='+foreign+'&reference=fixture_reference_12345');
    await expect(page.getByText(/Billing is unavailable for this project/)).toBeVisible();
    await expect(page.getByTestId('dashboard-billing')).toHaveCount(0);
    await page.getByRole('button',{name:'Return to selected project'}).click();
    await expect(plans).toBeVisible();
    expect(new URL(page.url()).searchParams.has('reference')).toBe(false);
    expect(new URL(page.url()).searchParams.has('billing_project')).toBe(false);
    expect(finance.some(path=>path.endsWith('/usd-quote'))).toBe(true);
  } finally {await context.close();}
});

for(const status of [401,503])test('Production billing failure '+status+' never displays preview or payment controls',async({page})=>{
  const projectId='11111111-1111-4111-8111-111111111111';
  await page.route('**/api/dashboard/live**',route=>{
    expect(route.request().method()).toBe('GET');
    const section=new URL(route.request().url()).searchParams.get('section');
    return route.fulfill({json:section?{allowance:liveBillingFixture().workspace_allowance}:{user:accountFixture().user,
      memberships:[{account_id:emptyWorkspaceId,account_name:'Fixture Workspace',role:'owner'}],
      projects:[{id:projectId,account_id:emptyWorkspaceId,name:'Verified Project',slug:'verified',role:'owner',environment:'production',is_active:true}]}});
  });
  let reads=0;
  await page.route('**/api/control/projects/**/billing**',route=>{
    expect(route.request().method()).toBe('GET');
    expect(new URL(route.request().url()).pathname).toBe('/api/control/projects/'+projectId+'/billing');
    reads++;
    return route.fulfill({status,json:{detail:'Fixture unavailable'}});
  });
  await page.goto('/dashboard?mode=production&section=billing');
  await expect(page.getByText(/Payment history and offers are temporarily unavailable/)).toBeVisible();
  await expect(page.getByRole('button',{name:/Buy Flex credits|Get Flex quote|Upgrade to Team/})).toHaveCount(0);
  await expect(page.getByText(/Local dashboard preview|Local billing preview|PREVIEW_FLEX_/)).toHaveCount(0);
  expect(reads).toBe(1);
});

test('Production Billing viewer sees only scoped allowance, not payment history or checkout',async({page})=>{
  const projectId='11111111-1111-4111-8111-111111111111';
  let scoped=0,finance=0;
  await page.route('**/api/dashboard/live**',route=>{
    expect(route.request().method()).toBe('GET');
    const params=new URL(route.request().url()).searchParams;
    if(params.has('section')){
      expect(params.get('project')).toBe(projectId);
      if(params.get('section')==='billing')scoped++;
      return route.fulfill({json:{allowance:liveBillingFixture().workspace_allowance}});
    }
    return route.fulfill({json:{user:accountFixture().user,
      memberships:[{account_id:emptyWorkspaceId,account_name:'Viewer Workspace',role:'viewer'}],
      projects:[{id:projectId,account_id:emptyWorkspaceId,name:'Viewer Project',slug:'viewer',role:'viewer',environment:'production',is_active:true}]}});
  });
  await page.route('**/api/control/projects/**/billing**',route=>{finance++;return route.abort();});
  await page.goto('/dashboard?mode=production&section=billing');
  await expect(page.getByText(/Only workspace owners can view payment history/)).toBeVisible();
  await expect(page.getByTestId('dashboard-billing')).toHaveCount(0);
  await expect(page.getByRole('button',{name:/Buy Flex credits|Get Flex quote|Upgrade to Team/})).toHaveCount(0);
  await expect.poll(()=>scoped).toBeGreaterThan(0);
  expect(finance).toBe(0);
});

test('invalid Testing credit quantities do not create local receipts or reach live billing', async ({page})=>{
  await page.setViewportSize({width:1366,height:768});
  const requests:string[]=[];
  await page.route('**/api/**',route=>{requests.push(route.request().url());return route.abort();});
  await mockEmptyProductionInventory(page);
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Billing & Quota');
  await expect(page.getByLabel('Custom Credit Amount')).toHaveCount(0);
  const receipt=page.getByRole('row').filter({hasText:'PREVIEW_FLEX_'});
  await expect(receipt).toHaveCount(0);
  await page.getByRole('button',{name:/Buy 50,000 Flex Credits/}).click();
  await expect(receipt).toHaveCount(1);
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByText(/Billing is unavailable for this project/)).toBeVisible();
  await expect(receipt).toHaveCount(0);
  await expect(page.getByLabel('Custom Credit Amount')).toHaveCount(0);
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(receipt).toHaveCount(1);
  expect(requests).toEqual([]);
});

// Legacy preview storage is untrusted. Never expose its records, references,
// or fabricated balances in the guarded disconnected dashboard.
test('preview billing stays in memory, isolates modes and clears legacy receipts', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.addInitScript(() => {
    if (sessionStorage.getItem('seeded-preview-billing-fixture')) return;
    sessionStorage.setItem('seeded-preview-billing-fixture', '1');
    for (const mode of ['Testing', 'Production']) {
      const prefix = 'hookstride.dashboard.preview.v2:' + mode + ':';
      localStorage.setItem(prefix + 'billing', JSON.stringify([{
        id: 'legacy-fixture', date: '2026-01-01', description: 'LEGACY_PRIVATE_RECEIPT_FIXTURE',
        reference: 'fixture-reference-not-real', amount: '$999', status: 'Active',
      }]));
      localStorage.setItem(prefix + 'plan', JSON.stringify('flex'));
      localStorage.setItem(prefix + 'flex-balance', JSON.stringify(999999));
    }
    localStorage.setItem('preview-nonbilling-sentinel', 'keep');
  });
  await mockEmptyProductionInventory(page);
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page, 'Billing & Quota');
  await expect(page.getByText('LEGACY_PRIVATE_RECEIPT_FIXTURE')).toHaveCount(0);
  await expect(page.getByText('PREVIEW_TEAM_90817263')).toBeVisible();
  const assertNoReceipts = async () => {
    const state = await page.evaluate(() => ({
      matches: Object.keys(localStorage).filter(key =>
        /^hookstride\.dashboard\.preview\.v2:(Testing|Production):(billing|plan|flex-balance)$/.test(key)),
      preserved: localStorage.getItem('preview-nonbilling-sentinel'),
      sessionIncludesReceipt: JSON.stringify(sessionStorage).includes('PREVIEW_FLEX_'),
    }));
    expect(state).toEqual({matches: [], preserved: 'keep', sessionIncludesReceipt: false});
  };
  await expect.poll(async () => page.evaluate(() =>
    Object.keys(localStorage).some(key => /^hookstride\.dashboard\.preview\.v2:(Testing|Production):(billing|plan|flex-balance)$/.test(key)),
  )).toBe(false);
  await assertNoReceipts();

  await page.getByRole('button',{name:/Buy 50,000 Flex Credits/}).click();
  const row = page.getByRole('row').filter({hasText: 'PREVIEW_FLEX_'});
  await expect(row).toBeVisible();
  await assertNoReceipts();
  await page.getByRole('button', {name:'Production', exact:true}).click();
  await expect(page.getByText(/Billing is unavailable for this project/)).toBeVisible();
  await expect(row).toHaveCount(0);
  await page.getByRole('button', {name:'Testing', exact:true}).click();
  await expect(row).toBeVisible();

  await page.reload();
  await expect(page.getByText('PREVIEW_TEAM_90817263')).toBeVisible();
  await expect(row).toHaveCount(0);
  await assertNoReceipts();
});

test('customer portal test receipt is persistent and only available in Testing',async({page})=>{
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Customer Portal');
  await page.getByRole('button',{name:'Send Customer Test Event',exact:true}).click();
  await expect(page.getByText('Last customer test · Simulated',{exact:true})).toBeVisible();
  await page.reload();
  await navigate(page,'Customer Portal');
  await expect(page.getByText('Last customer test · Simulated',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByText('Last customer test · Simulated',{exact:true})).toHaveCount(0);
});

test('team invitations can be edited and canceled without affecting the other environment', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await mockEmptyProductionInventory(page);
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Workspace & Team');
  const email='new-member@example.invalid';
  await page.getByPlaceholder('colleague@company.com').fill(email);
  await page.getByRole('button',{name:'Send Workspace Invite'}).click();
  const role=page.getByLabel('Role for '+email,{exact:true});
  await expect(role).toHaveValue('Developer');
  await role.selectOption('Viewer');
  await page.reload();
  await navigate(page,'Workspace & Team');
  await expect(role).toHaveValue('Viewer');
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(role).toHaveCount(0);
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(role).toHaveValue('Viewer');
  await page.getByRole('button',{name:'Remove member '+email,exact:true}).click();
  await page.getByRole('dialog',{name:'Remove team member'}).getByRole('button',{name:'Confirm Removal'}).click();
  await expect(role).toHaveCount(0);
});

test('project resource counts reflect the actual environment inventory', async ({page})=>{
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Projects');
  const project=page.getByRole('heading',{name:'Checkout Core',exact:true}).locator('../../../..');
  await expect(project).toContainText('3 dest');
  await navigate(page,'Destinations');
  await page.getByRole('button',{name:'Delete destination Primary Order Fulfillment',exact:true}).click();
  await page.getByRole('dialog',{name:'Delete destination',exact:true}).getByRole('button',{name:'Confirm Deletion'}).click();
  await navigate(page,'Projects');
  await expect(project).toContainText('2 dest');
  await page.reload();
  await navigate(page,'Projects');
  await expect(project).toContainText('2 dest');
});

test('session revocation excludes this browser and deletion requires exact email and acceptance',async({page})=>{
  const current = {id:'11111111-1111-4111-8111-111111111111',device:'This browser',current:true,ip:null,last_active:null};
  const other = {...current,id:'22222222-2222-4222-8222-222222222222',device:'Second browser',current:false,last_active:'2026-12-21T08:30:15Z'};
  let revoked = false;
  await page.route('**/api/dashboard/account**', route=>{
    if (route.request().method()==='POST') {
      expect(route.request().postDataJSON()).toEqual({session_id:other.id});
      revoked=true;
      return route.fulfill({status:204});
    }
    const pageTwo = route.request().url().endsWith('page=2');
    return route.fulfill({json:{...accountFixture(),session_page:{
      sessions:pageTwo?[other]:[current],has_more:!revoked&&!pageTwo,next_page:revoked||pageTwo?null:2,
    }}});
  });
  let attempts=0;
  await page.route('**/api/account/deletion',route=>{
    expect(route.request().method()).toBe('DELETE');
    expect(route.request().postDataJSON()).toEqual({confirmation_email:'fixture@example.invalid'});
    return ++attempts===1 ? route.fulfill({status:403,json:{detail:'Sign in again.'}}) : route.fulfill({status:202});
  });
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'Account Settings');
  await page.getByRole('button',{name:'Load more'}).click();
  await expect(page.getByText('Second browser')).toBeVisible();
  await expect(page.locator('time[datetime="2026-12-21T08:30:15Z"]')).toHaveText('21 Dec 2026, 08:30:15 UTC');
  await expect(page.locator('time[datetime="2026-10-01"]')).toHaveText('1 Oct 2026');
  await page.getByRole('button',{name:'Revoke Session'}).click();
  await expect(page.getByText('Active Login Sessions (1)')).toBeVisible();
  await expect(page.getByText('Second browser')).toHaveCount(0);
  await page.getByRole('button',{name:'Delete Account',exact:true}).click();
  const confirm = page.getByLabel('Confirm account deletion');
  await confirm.fill('fixture@example.invalid ');
  const submit = page.getByRole('button',{name:'Permanently Delete Account'});
  await expect(submit).toBeDisabled();
  await confirm.fill('fixture@example.invalid');
  await submit.click();
  await expect(page.getByText('Sign in again.')).toBeVisible();
  await submit.click();
  await expect(page).toHaveURL(/account\/deletion\/complete/);
});

test('open dashboard and event inspector react to system theme changes in place', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await page.emulateMedia({colorScheme:'dark'});
  await page.addInitScript(() => localStorage.setItem('webhook-docs-theme','light'));
  await page.goto('/dashboard-test');
  await navigate(page, 'Delivery Inspector', true);
  await assertThemeAndViewport(page, 'dark');
  await expect(page.getByRole('button',{name:/switch to (dark|light) mode/i})).toHaveCount(0);
  const firstEvent = page.getByRole('button',{name:/^Inspect event /}).first();
  await firstEvent.focus();
  await page.keyboard.press('Enter');
  const inspector = page.getByRole('dialog',{name:'Delivery inspector event details'});
  await expect(inspector).toBeVisible();
  await expect(inspector.getByRole('button',{name:'Close event details'})).toBeFocused();
  await page.emulateMedia({colorScheme:'light'});
  await assertThemeAndViewport(page, 'light');
  await expect(inspector).toHaveCSS('background-color', 'rgb(255, 255, 255)');
  await inspector.getByRole('button',{name:'Close event details'}).click();
  await expect(firstEvent).toBeFocused();
  await expect(page.getByRole('heading',{name:'Delivery Inspector',exact:true})).toBeVisible();
  await page.emulateMedia({colorScheme:'dark'});
  await assertThemeAndViewport(page, 'dark');
});

for (const mobile of [false, true]) test((mobile ? 'mobile ' : 'desktop ') + 'Security enrolls TOTP inside the dashboard and refreshes account status', async ({page}) => {
  let enabled = false;
  const secret = 'JBSWY3DPEHPK3PXP';
  await page.route('**/api/account/authenticator', route =>
    route.fulfill({json:{enabled,can_enable:!enabled,can_disable:false}}));
  await page.route('**/api/account/authenticator/backup-passkeys', route =>
    route.fulfill({json:{available:false,passkeys:[]}}));
  await page.route('**/api/auth/mfa/settings', route => {
    expect(route.request().postDataJSON()).toEqual({action:'enable'});
    return route.fulfill({json:{success:true}});
  });
  await page.route('**/api/auth/mfa/enroll', route =>
    route.fulfill({json:{secret,uri:'otpauth://totp/fixture?secret='+secret}}));
  await page.route('**/api/auth/mfa/complete', route => {
    enabled = route.request().postDataJSON().code === '123456';
    return enabled ? route.fulfill({json:{success:true,recovery_codes:['fixture-recovery']}})
      : route.fulfill({status:400,json:{detail:'Invalid code.'}});
  });
  if (mobile) await page.setViewportSize({width:390,height:844});
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'API Keys & Security',mobile);
  const url = page.url();
  const launch = page.getByRole('button',{name:'Enable TOTP Authenticator App'});
  await launch.click();
  const dialog = page.getByRole('dialog',{name:'Enable two-step verification'});
  await expect(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(launch).toBeFocused();
  await launch.click();
  await dialog.getByRole('button',{name:'Continue to MFA setup'}).click();
  await expect(dialog.getByRole('img',{name:/scan this QR code/i})).toBeVisible();
  await expect(page).toHaveURL(url);
  for (const code of ['111111','123456']) {
    await dialog.getByLabel('Authenticator code').fill(code);
    await dialog.getByRole('button',{name:'Verify and enable'}).click();
    if (code === '111111') await expect(dialog.getByRole('alert')).toHaveText('Invalid code.');
  }
  const recovery = page.getByRole('dialog',{name:'Save your recovery codes'});
  await expect(recovery).toContainText('fixture-recovery');
  await recovery.getByRole('button',{name:'Done'}).click();
  await expect(page.getByTestId('totp-status')).toHaveText('Enabled');
  await expect(page).toHaveURL(url);
  expect(await page.evaluate(() => JSON.stringify(localStorage)+JSON.stringify(sessionStorage)))
    .not.toMatch(/JBSWY3DPEHPK3PXP|fixture-recovery/);
});

test('Security lists backup passkeys and requires confirmation to revoke one', async ({page}) => {
  const id = 'ad807e22-20f0-48ef-9d47-f69011d1d094';
  let revoked = false;
  await page.route('**/api/account/authenticator', route =>
    route.fulfill({json:{enabled:true,can_disable:false}}));
  await page.route('**/api/account/authenticator/backup-passkeys', route => {
    if (route.request().method() === 'GET') {
      const passkeys = revoked ? [] : [{id,created_at:'2026-12-21T12:00:00Z',last_used_at:null}];
      return route.fulfill({json:{available:true,passkeys}});
    }
    expect(route.request().postDataJSON()).toEqual({action:'revoke',id,code:'123456'});
    revoked = true;
    return route.fulfill({json:{revoked:true}});
  });
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'API Keys & Security');
  const card = page.getByText('Backup passkey added 21 Dec 2026').locator('..');
  await card.getByRole('button',{name:'Revoke',exact:true}).click();
  const form = page.locator('form').filter({hasText:'Confirm removal of this backup credential'});
  await form.getByRole('button',{name:'Cancel'}).click();
  expect(revoked).toBe(false);
  await card.getByRole('button',{name:'Revoke',exact:true}).click();
  await form.getByLabel('Current authenticator or recovery code').fill('123456');
  await form.getByRole('button',{name:'Confirm revoke'}).click();
  await expect(page.getByText('No backup passkeys registered.')).toBeVisible();
  await expect(card).toHaveCount(0);
});

test('Disable TOTP requires a current factor and stays in Security',async({page})=>{
  let enabled=true;
  await page.route('**/api/account/authenticator',route=>route.fulfill({json:{enabled,can_disable:enabled,can_enable:!enabled}}));
  await page.route('**/api/account/authenticator/backup-passkeys',route=>route.fulfill({json:{available:false}}));
  await page.route('**/api/auth/mfa/settings',route=>{
    expect(route.request().postDataJSON()).toEqual({action:'disable',code:'123456'});
    enabled=false;
    return route.fulfill({json:{success:true}});
  });
  await page.goto('/dashboard?mode=testing&section=overview');
  await navigate(page,'API Keys & Security');
  await page.getByRole('button',{name:'Disable TOTP Authenticator App'}).click();
  await page.getByLabel('Current authenticator or recovery code').fill('123456');
  await page.getByRole('button',{name:'Confirm turn off'}).click();
  await expect(page.getByRole('button',{name:'Enable TOTP Authenticator App'})).toBeVisible();
  await expect(page).toHaveURL(/\/dashboard\?mode=testing&section=security$/);
});

test('hardening always identifies the production project and rejects mismatched evidence',async({page})=>{
  const first='11111111-1111-4111-8111-111111111111';
  const second='44444444-4444-4444-8444-444444444444';
  const projects=[{id:first,name:'First'},{id:second,name:'Second'}].map(project=>({
    ...project,slug:project.name.toLowerCase(),account_id:emptyWorkspaceId,account_name:'Fixture Workspace',
    environment:'production',role:'owner',is_active:true,
  }));
  const requested:string[]=[];
  const observedAt=new Date().toISOString();
  await page.route('**/api/dashboard/live**',route=>{
    const query=new URL(route.request().url()).searchParams;
    expect(route.request().method()).toBe('GET');
    const section=query.get('section'), project=query.get('project');
    if(!section)return route.fulfill({json:{user:accountFixture().user,
      memberships:[{account_id:emptyWorkspaceId,account_name:'Fixture Workspace',role:'owner'}],projects}});
    expect([first,second]).toContain(project);
    if(section==='security-posture'){
      requested.push(project!);
      // Deliberately return the first project's receipt for the second.
      return route.fulfill({json:{project_id:first,environment:'production',policy_version:1,
        public_destination_policy:'required',diagnostic_redaction_policy:'required',
        runtime_verification:'recent_worker_observation',observed_at:observedAt}});
    }
    if(section==='security')return route.fulfill({json:{keys:[],catalog:null,canManage:false,create:false}});
    if(section==='billing')return route.fulfill({json:{allowance:{effective_plan:'free',event_quota:50000,events_remaining:50000}}});
    // Initial Production navigation may read overview before Security opens.
    if(section==='overview')return route.fulfill({json:{usage:{allowance:{effective_plan:'free',event_quota:50000}},metrics:null}});
    if(section==='logs'||section==='destinations')return route.fulfill({json:{results:[],count:0,hasNext:false}});
    if(section==='recovery-settings'||section==='throughput')return route.fulfill({status:503,json:{detail:'Fixture unavailable'}});
    throw new Error('Unexpected scoped dashboard read: '+section);
  });
  await page.route('**/api/account/authenticator',route=>route.fulfill({json:{enabled:false,can_enable:true}}));
  await page.goto('/dashboard?mode=production&section=security');
  await expect(page.getByText('Required policy',{exact:true})).toHaveCount(2);
  const panel=page.getByTestId('delivery-security-posture');
  await expect(panel).toContainText('Last checked:');
  await expect(panel).toContainText('Delivery service passed its network safety checks.');
  await expect(panel).toContainText('Applies only to the service checked.');
  await expect(panel.locator('time')).toHaveAttribute('datetime',observedAt);
  await expect(panel.locator('time')).toContainText(/\d{1,2} [A-Za-z]{3} \d{4}.*UTC/);
  await expect(panel.getByRole('button')).toHaveCount(0);
  await expect.poll(()=>requested.includes(first)).toBe(true);
  await page.locator('aside select').first().selectOption(second);
  await expect.poll(()=>requested.at(-1)).toBe(second);
  await expect(page.getByText('Required policy',{exact:true})).toHaveCount(0);
  await expect(page.getByText('Unavailable',{exact:true})).toHaveCount(2);
  await expect(panel).not.toContainText('Last checked:');
  await expect(panel.locator('time')).toHaveCount(0);
});


test('Testing preview key delete stays project-local and date-only expiration stays a calendar date', async ({page})=>{
  const writes:string[]=[];
  page.on('request',r=>{if(r.method()==='POST'&&r.url().includes('/api/dashboard/live'))writes.push(r.url());});
  await page.goto('/dashboard?mode=testing&section=security');
  const name='Primary Backend Worker';
  const row=page.getByRole('row').filter({hasText:name});
  await expect(row.locator('time')).toHaveText('2 May 2027');
  await expect(row.locator('time')).toHaveAttribute('datetime','2027-05-02');
  await page.getByRole('button',{name:'Delete API key '+name}).click();
  const dialog=page.getByRole('dialog',{name:'Delete API key'});
  await expect(dialog).toContainText('No live services are affected');
  await expect(dialog.getByRole('button',{name:'Confirm Deletion'})).toBeDisabled();
  await dialog.getByLabel('Confirm API key name').fill(name);
  await dialog.getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(row).toHaveCount(0);
  await page.reload();await expect(row).toHaveCount(0);
  expect(writes).toEqual([]);
});


test('live API key trash requires exact name and deletes active, revoked and expired scoped credentials only on 204', async ({page}) => {
  const workspaceId='22222222-2222-2222-2222-222222222222',projectId='11111111-1111-1111-1111-111111111111';
  const ids=['33333333-3333-3333-3333-333333333333','44444444-4444-4444-4444-444444444444','55555555-5555-5555-5555-555555555555'];
  const names=['Active fixture','Revoked fixture','Expired fixture'];
  let keys=names.map((name,i)=>({id:ids[i],name,masked_key:'fixture…1234',scopes:null,is_active:i!==1,revoked_at:i===1?'2026-01-01T00:00:00Z':null,expires_at:i===2?'2026-01-01T00:00:00Z':'2099-01-01T00:00:00Z'}));
  const writes:unknown[]=[]; let unavailable=false, denied=false, viewer=false;
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON();writes.push(body);
      if(denied)return route.fulfill({status:403,json:{detail:'Forbidden'}});
      if(unavailable)return route.fulfill({status:503,json:{detail:'Deletion not confirmed'}});
      const key=keys.find(k=>k.id===body.key_id);
      if(body.key_action!=='delete'||body.project_id!==projectId||!key||body.confirmation_name!==key.name)return route.fulfill({status:400,json:{detail:'Invalid'}});
      keys=keys.filter(k=>k.id!==key.id);return route.fulfill({status:204,body:''});
    }
    if(url.searchParams.get('section')==='security')return route.fulfill({json:{keys,canManage:!viewer,create:!viewer,remove:!viewer,catalog:{scopes:[]}}});
    if(url.searchParams.has('section'))return route.fulfill({json:{}});
    return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid'},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:viewer?'viewer':'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:viewer?'viewer':'owner',is_active:true}]}});
  });
  await page.goto('/dashboard?mode=production&section=security');
  const trash=(name:string)=>page.getByRole('button',{name:'Delete API key '+name,exact:true});
  const row=(name:string)=>page.getByRole('row').filter({hasText:name});
  await expect(row(names[0]).locator('time')).toHaveText('1 Jan 2099, 00:00:00 UTC');
  await expect(row(names[0]).locator('time')).toHaveAttribute('datetime','2099-01-01T00:00:00Z');
  await expect(row(names[2])).toContainText('Expired');
  await expect(row(names[1])).toContainText('Revoked');
  await trash(names[0]).click();
  const dialog=page.getByRole('dialog',{name:'Delete API key'});
  await expect(dialog).toContainText('Applications using an active key will lose access');
  const confirm=dialog.getByRole('button',{name:'Confirm Deletion'});
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel('Confirm API key name').fill('wrong');
  await expect(confirm).toBeDisabled();
  await dialog.getByRole('button',{name:'Cancel',exact:true}).click();
  expect(writes).toHaveLength(0);
  unavailable=true;
  await trash(names[0]).click();await dialog.getByLabel('Confirm API key name').fill(names[0]);await confirm.click();
  await expect(dialog.getByRole('alert')).toHaveText('Deletion not confirmed');
  await expect(row(names[0])).toBeVisible();
  await dialog.getByRole('button',{name:'Cancel',exact:true}).click();
  unavailable=false;
  for(const n of names){
    await trash(n).click();await dialog.getByLabel('Confirm API key name').fill(n);await confirm.click();
    await expect(row(n)).toHaveCount(0);
  }
  expect(writes).toEqual([0,0,1,2].map(i=>({key_action:'delete',project_id:projectId,key_id:ids[i],confirmation_name:names[i]})));
  // Role denial invalidates access and removes stale inventory rather than reporting success.
  keys=[{id:ids[0],name:names[0],masked_key:'fixture…1234',scopes:null,is_active:true,revoked_at:null,expires_at:'2099-01-01T00:00:00Z'}];
  viewer=true;await page.reload();await expect(trash(names[0])).toBeDisabled();
  viewer=false;await page.reload();await expect(trash(names[0])).toBeEnabled();
  denied=true;await trash(names[0]).click();await dialog.getByLabel('Confirm API key name').fill(names[0]);await confirm.click();
  await expect(page.getByText('API key inventory is no longer authorized.')).toBeVisible();
  await expect(row(names[0])).toHaveCount(0);
  expect(keys).toHaveLength(1);
  expect(await page.evaluate(()=>JSON.stringify(localStorage)+JSON.stringify(sessionStorage))).not.toContain(ids[0]);
});

test('Production customer portal requires an upgrade on Free',async({page})=>{
  const project='11111111-1111-1111-1111-111111111111', account='22222222-2222-2222-2222-222222222222';
  await page.route('**/api/dashboard/live**',route=>route.fulfill({json:{
    user:{id:12,email:'fixture@example.invalid'},capabilities:{},memberships:[{account_id:account,account_name:'Fixture',role:'owner'}],
    projects:[{id:project,account_id:account,account_name:'Fixture',name:'Project',slug:'project',environment:'production',role:'owner',is_active:true}]}}));
  await page.route('**/portal-sessions',route=>route.fulfill({status:403,json:{detail:"Customer Portal requires Flex or higher."}}));
  await page.goto('/dashboard?mode=production&section=portal');
  await expect(page.getByText('Customer Portal · Requires Flex+')).toBeVisible();
  await expect(page.getByLabel('Portal Brand Name')).toHaveCount(0);
  await page.getByRole('button',{name:'View upgrade options'}).click();
  await expect(page).toHaveURL(/section=billing/);
});

test('Production customer portal scopes subscriptions and revokes access',async({page,context})=>{
  const site="http://127.0.0.1:3213";
  const project='11111111-1111-1111-1111-111111111111', account='22222222-2222-2222-2222-222222222222';
  const brand={name:'Merchant',accent:'#6366f1',logo:'',hostname:'',verified:false};
  const token='a'.repeat(43),expires=new Date(Date.now()+300000).toISOString();
  await page.route('**/api/dashboard/live**',route=>route.fulfill({json:{
    user:{id:12,email:'fixture@example.invalid'},capabilities:{},memberships:[{account_id:account,account_name:'Fixture',role:'owner'}],
    projects:[{id:project,account_id:account,account_name:'Fixture',name:'Project',slug:'project',environment:'production',role:'owner',is_active:true}]}}));
  const writes:unknown[]=[];
  await page.route('**/portal-sessions',route=>{
    const req=route.request();
    if(req.method()==='GET')return route.fulfill({json:{plan:'team',brand,destinations:[{id:project,name:'Receiver',expires:null,
      routes:[{id:account,source:'Store',event:'order.created',enabled:true},{id:project,source:'Other',event:'order.created',enabled:true}]}]}});
    const body=req.postDataJSON();writes.push(body);
    return route.fulfill({json:body.action==='issue'?{token,expires,hostname:''}:{revoked:true}});
  });
  await page.goto('/dashboard?mode=production&section=portal');
  await page.getByLabel(/Store · order.created/).check();
  await expect(page.getByLabel(/Other · order.created/)).toBeDisabled();
  await page.getByRole('button',{name:'Create customer link'}).click();
  const open=page.getByRole('link',{name:'Open portal'});
  await expect(open).toHaveAttribute('href',site+'/portal#'+token);
  expect(writes[0]).toEqual({action:'issue',destination:project,routes:[account]});
  await context.route('**/api/customer-portal',route=>{
    expect(route.request().headers()['x-portal-session']).toBe(token);
    return route.fulfill({json:{brand,receiver:'example.invalid',expires,subscriptions:[{id:account,event:'order.created',enabled:true}]}});
  });
  const [guest]=await Promise.all([page.waitForEvent('popup'),open.click()]);
  await expect(guest.getByText('Receiving host · example.invalid')).toBeVisible();
  expect(guest.url()).not.toContain(token);
  await guest.close();
  page.once('dialog',d=>d.accept());
  await page.getByRole('button',{name:'Revoke link'}).click();
  await expect(open).toHaveCount(0);
  expect(writes[1]).toMatchObject({action:'revoke',destination:project});
});

test('Production Billing verifies Custom pricing before submitting a scoped review', async ({browser})=>{
  const site='https://127.0.0.1:3215';
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  try {
    await context.addCookies([{name:'hookstride_web_session',value:signedFixtureCookie('whrctl_billing_usd_owner_fixture_only'),url:site,httpOnly:true}]);
    const page=await context.newPage();
    let reviews=0;
    await page.route('**/api/support/tickets',route=>{
      const body=route.request().postDataJSON();
      expect(body.project_id).toBe('11111111-1111-1111-1111-111111111111');
      expect(body.category).toBe('billing');
      expect(body.description).toContain('Projects: 12');
      reviews++;
      return route.fulfill({json:{reference:'review-123'}});
    });
    await page.goto(site+'/dashboard?mode=production&section=billing');
    const plans=page.getByRole('region',{name:'Billing plans'});
    await expect(plans).toContainText('3 polling consumer groups');
    await expect(plans).toContainText('90-day event history');
    const custom=page.getByRole('region',{name:'Custom plan'});
    await custom.getByText('Configure Custom').click();
    await expect(custom).toContainText('1 / 1 projects');
    const history=custom.getByLabel('Retention (days)');
    await history.selectOption('7');
    await expect(history).toHaveValue('7');
    await history.selectOption('360');
    await history.selectOption('90');
    await custom.getByLabel('Projects').fill('12');
    await custom.getByText('Calculate estimate').click();
    await expect(custom).toContainText(/USD\s*104.00/);
    await expect(custom).toContainText('Additional projects');
    expect(reviews).toBe(0);
    await custom.getByText('Request Custom quote').click();
    await expect(custom).toContainText('review-123');
    expect(reviews).toBe(1);
  } finally {await context.close();}
});


// The same signed browser -> actual BFF -> private synthetic TLS upstream
// used for billing checkout tests. Nothing can contact a real payment service.
async function teamBillingBrowser(browser: import("@playwright/test").Browser, scenario: string, mobile=false) {
  const site="https://127.0.0.1:3215";
  const context=await browser.newContext({ignoreHTTPSErrors:true, ...(mobile?{viewport:{width:390,height:844}}:{})});
  await context.addCookies([{
    name:"hookstride_web_session", value:signedFixtureCookie("whrctl_billing_team_"+scenario+"_fixture_only"),
    url:site, httpOnly:true,
  }]);
  const page=await context.newPage();
  const mutations:{method:string;path:string;body:unknown}[]=[];
  await page.route("**/api/display-currency",route=>route.fulfill({json:{
    rates:{USD:0.1,EUR:0.09,updatedAt:"2026-12-28T00:00:00Z"},
  }}));
  await page.route("**/api/control/projects/**/billing**",route=>{
    const r=route.request();
    if(r.method()!=="GET") mutations.push({
      method:r.method(),path:new URL(r.url()).pathname,body:r.postData()?r.postDataJSON():null,
    });
    return route.continue();
  });
  await page.route("https://checkout.paystack.com/**",route=>route.abort());
  await page.goto(site+"/dashboard?mode=production&section=billing");
  await expect(page.getByTestId("dashboard-billing")).toBeVisible();
  return {context,page,mutations,
    free:page.getByTestId("billing-plan-grid").locator("article").filter({has:page.getByRole("heading",{name:"Free",exact:true})}),
    renewal:page.getByRole("region",{name:"Workspace Team renewal"}),
  };
}

test("Team Free card uses explicit scoped nonrenewal and never changes paid access immediately",async({browser})=>{
  const {context,page,mutations,free,renewal}=await teamBillingBrowser(browser,"downgrade");
  try {
    const button=free.getByRole("button",{name:"Downgrade to Free"});
    await expect(button).toBeVisible();
    await expect(free).not.toContainText("27 Jan 2027");
    await expect(free).not.toContainText("1 Feb 2027");
    await expect(free).not.toContainText("Free event capacity may not restore");
    await expect(free).not.toContainText("Future Team renewals are off");
    await expect(renewal.getByText(/Team access is paid through/)).toHaveCount(1);
    await expect(renewal.getByText(/Free event capacity may not restore until/)).toHaveCount(1);
    await expect(renewal).toContainText("27 Jan 2027");
    await expect(renewal).toContainText("1 Feb 2027");
    await expect(renewal).toContainText("Running out of credits does not end your paid period");
    await expect(renewal).toContainText("Funded deliveries continue");
    await expect(renewal).toContainText("up to 24 hours when credit holding is available");
    await expect(renewal).toContainText("retryable response");
    await expect(renewal).not.toContainText("UTC UTC");
    page.once("dialog",async dialog=>{
      expect(dialog.message()).toContain("Team access remains paid through");
      expect(dialog.message()).toContain("Free event capacity may not restore until");
      await dialog.dismiss();
    });
    await button.click();
    expect(mutations).toEqual([]);
    page.once("dialog",dialog=>dialog.accept());
    await button.click();
    await expect(free.getByRole("button",{name:"Downgrade scheduled"})).toBeDisabled();
    await expect(free).not.toContainText("Team access remains paid");
    await expect(free).not.toContainText("Future Team renewals are off");
    await expect(free).not.toContainText("1 Feb 2027");
    await expect(free).not.toContainText("27 Jan 2027");
    await expect(renewal).toContainText("Future Team renewals are off");
    await expect(renewal.getByText(/Team access is paid through/)).toHaveCount(1);
    await expect(renewal.getByText(/Free event capacity may not restore until/)).toHaveCount(1);
    await expect(page.getByTestId("billing-plan-grid").locator("article").filter({
      has:page.getByRole("heading",{name:"Team",exact:true}),
    })).toContainText("Current Plan");
    expect(mutations).toEqual([{
      method:"POST",path:"/api/control/projects/11111111-1111-1111-1111-111111111111/billing/workspace-downgrade",
      body:{target_plan:"free",expected_paid_until:"2027-01-27T18:56:23Z",confirm:true},
    }]);
    await expect(renewal.getByRole("button",{name:"Enable",exact:true})).toHaveCount(0);
    await expect(button).toHaveCount(0);
  }finally{await context.close();}
});

test("Compact Team Disable confirms existing authority; one-time USD checkout explains manual renewal",async({browser})=>{
  const enabled=await teamBillingBrowser(browser,"disable");
  try{
    await expect(enabled.renewal.getByRole("button",{name:"Disable",exact:true})).toBeVisible();
    enabled.page.once("dialog",async dialog=>{
      expect(dialog.message()).toContain("Flex credits stay intact");
      expect(dialog.message()).not.toContain("UTC UTC");
      await dialog.accept();
    });
    await enabled.renewal.getByRole("button",{name:"Disable",exact:true}).click();
    await expect(enabled.renewal.getByRole("button",{name:"Disable",exact:true})).toHaveCount(0);
    await expect(enabled.renewal.getByRole("button",{name:"Enable",exact:true})).toHaveCount(0);
    expect(enabled.mutations).toEqual([{
      method:"DELETE",path:"/api/control/projects/11111111-1111-1111-1111-111111111111/billing/workspace-team-renewal",body:null,
    }]);
  }finally{await enabled.context.close();}
  const off=await teamBillingBrowser(browser,"nonrenewing",true);
  try{
    await expect(off.free.getByRole("button",{name:"Downgrade scheduled"})).toBeDisabled();
    await expect(off.free).not.toContainText("Future Team renewals are off");
    await expect(off.free).not.toContainText("27 Jan 2027");
    await expect(off.free).not.toContainText("1 Feb 2027");
    await expect(off.renewal).toContainText("Future Team renewals are off");
    await expect(off.renewal.getByText(/Team access is paid through/)).toHaveCount(1);
    await expect(off.renewal.getByText(/Free event capacity may not restore until/)).toHaveCount(1);
    await expect(off.renewal).toContainText("up to 24 hours when credit holding is available");
    await expect(off.free.getByRole("button",{name:"Downgrade to Free"})).toHaveCount(0);
    await expect(off.renewal.getByRole("button",{name:"Enable",exact:true})).toHaveCount(0);
    await expect(off.renewal).toContainText("Your current payment will not renew automatically");
    await expect(off.renewal).toContainText("select Team again");
    await expect(off.renewal.getByRole("button",{name:"Review Team checkout"})).toHaveCount(0);
    expect(off.mutations).toEqual([]);
  }finally{await off.context.close();}
});

test("Eligible legacy checkout only opts in after explicit consent and second confirmation",async({browser})=>{
  const {context,page,mutations,renewal}=await teamBillingBrowser(browser,"legacy_eligible");
  try{
    await renewal.getByRole("button",{name:"Enable",exact:true}).click();
    const button=renewal.getByRole("button",{name:"Review Team checkout"});
    await expect(renewal).toContainText(/USD\s*17\.30 per 30 days/);
    await expect(button).toBeDisabled();
    await renewal.getByRole("checkbox",{name:/I authorize the Team amount confirmed at Paystack/}).check();
    await expect(button).toBeEnabled();
    page.once("dialog",async dialog=>{
      expect(dialog.message()).toContain("every 30 days on an eligible reusable card");
      await dialog.dismiss();
    });
    await button.click();
    expect(mutations).toEqual([]);
    const checkoutReply=page.waitForResponse(response=>
      new URL(response.url()).pathname.endsWith("/billing/checkout") && response.request().method()==="POST",
    );
    page.once("dialog",dialog=>dialog.accept());
    await button.click();
    expect((await checkoutReply).status()).toBe(200);
    await expect.poll(()=>mutations.length).toBe(1);
    expect(mutations[0]).toEqual({
      method:"POST",path:"/api/control/projects/11111111-1111-1111-1111-111111111111/billing/checkout",
      body:{plan_code:"team",auto_renew:true,expected_plan_amount_minor:17300,expected_plan_currency:"GHS"},
    });
  }finally{await context.close();}
});

for(const [scenario,message] of [
  ["flex","Your Flex credits stay intact"],
  ["pending","Payment verification or billing review is pending"],
  ["reconciliation","Free allowance awaiting reconciliation"],
  ["custom","Your Custom agreement is managed separately"],
] as const)test("Free card does not forge an available downgrade for "+scenario,async({browser})=>{
  const {context,free,renewal,mutations}=await teamBillingBrowser(browser,scenario);
  try{
    await expect(free).toContainText(message);
    if(scenario==="custom"){
      const page=free.page();
      await expect(page.getByText(/Projects share the limit.*lower request limits/)).toBeVisible();
      await expect(free).toContainText("up to 10 events/s");
      await expect(page.getByTestId("billing-plan-grid")).not.toContainText("Unlimited API keys");
      await expect(page.getByTestId("billing-plan-grid").getByRole("button")).toHaveCount(0);
      await expect(page.getByText("Flex Credit Builder",{exact:true})).toHaveCount(0);
      await expect(page.getByRole("region",{name:"Custom plan"})).toContainText("Current plan");
    }
    if(scenario==="reconciliation"){
      await expect(free).not.toContainText("1 Feb 2027");
      await expect(renewal.getByText(/Free event capacity may not restore until/)).toHaveCount(1);
      await expect(renewal).toContainText("1 Feb 2027");
    }
    await expect(free.getByRole("button",{name:"Downgrade to Free"})).toHaveCount(0);
    expect(mutations).toEqual([]);
  }finally{await context.close();}
});


for (const [scenario, plan] of [
  ["nonrenewing", "Team"],
  ["active_flex", "Flex"],
  ["free_lower", "Free"],
] as const) test("Free offering remains catalog-specific while current plan is "+plan, async({browser})=>{
  const {context,page,free,mutations}=await teamBillingBrowser(browser,scenario);
  try {
    await expect(free).toContainText("50,000 events / month");
    await expect(free).not.toContainText("Allowance not reported");
    await expect(free).not.toContainText("1,234 events / month");
    const current=page.getByTestId("billing-plan-grid").locator("article").filter({
      has:page.getByRole("heading",{name:plan,exact:true}),
    });
    await expect(current).toContainText("Current Plan");
    expect(mutations).toEqual([]);
  } finally {await context.close();}
});

for (const scenario of ["missing_free","invalid_free"] as const)
  test("Free offering refuses missing or invalid authoritative catalog: "+scenario,async({browser})=>{
    const {context,free,mutations}=await teamBillingBrowser(browser,scenario);
    try {
      await expect(free).toContainText("Allowance not reported");
      await expect(free).not.toContainText("1,234 events / month");
      expect(mutations).toEqual([]);
    } finally {await context.close();}
  });

test('independent notification rules survive email removal', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  const id='11111111-1111-4111-8111-111111111111';
  const membership={account_id:emptyWorkspaceId,account_name:'Fixture Workspace',role:'owner'};
  const project={...membership,id,name:'Alert project',slug:'alerts',environment:'production',is_active:true};
  const email={kind:'email',eligible:true,configured:true,enabled:true,failure:false,recovery:false};
  const slack={...email,kind:'slack',configured:false,enabled:false};
  await page.route('**/api/**',route=>route.fulfill({status:404,json:{}}));
  await page.route('**/api/dashboard/live**',route=>route.fulfill({json:{
    user:accountFixture().user,projects:[project],memberships:[membership],
  }}));
  await page.route('**/api/projects/'+id+'/**',route=>{
    const request=route.request();
    const path=new URL(request.url()).pathname;
    if(request.method()!=='GET'){
      if(path.endsWith('/channels/email')){
        expect(request.postDataJSON()).toEqual({remove:true});
        Object.assign(email,{configured:false,enabled:false});
      }else{
        expect(path).toMatch(/channels\/slack$/);
        const {failure,recovery,...credentials}=request.postDataJSON();
        expect(Object.keys(credentials)).toEqual(slack.configured?[]:['url']);
        Object.assign(slack,{configured:true,enabled:true,failure,recovery});
      }
    }
    return route.fulfill({json:path.includes('/channels')?{channels:[email,slack]}:{enabled:false}});
  });
  await page.goto('/dashboard?mode=production&section=alerts');
  await page.getByRole('button',{name:'Add Channel'}).click();
  await page.getByLabel('Notification destination').fill('https://hooks.slack.com/services/T123/B456/FixtureOnly');
  await page.getByLabel('Delivery recovery').check();
  await page.getByLabel('Delivery failure').uncheck();
  await page.getByRole('button',{name:'Save Channel'}).click();
  const card=(name:string)=>page.getByRole('heading',{name,exact:true}).locator('../..');
  await expect(card('Slack')).toContainText('Recovery');
  await card('Email').getByText('Delete').click();
  await page.getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(card('Email')).toHaveCount(0);
  await card('Slack').getByText('Edit').click();
  await expect(page.getByLabel('Delivery recovery')).toBeChecked();
  await page.getByLabel('Delivery failure').check();
  await page.getByRole('button',{name:'Save Channel'}).click();
  await expect(card('Slack')).toContainText('Failure');
  expect(slack.recovery).toBe(true);
});
test("USD Team optional renewal is bound to one reviewed quote", async ({browser}) => {
  const {context,page,mutations}=await teamBillingBrowser(browser,"nonrenewing");
  try {
    const renew=page.getByRole("button",{name:"Renew Team",exact:true});
    await renew.click();
    const section=page.getByRole("region",{name:"Review checkout quote"});
    const opt=section.getByRole("checkbox",{name:/Automatically renew Team/});
    await expect(opt).not.toBeChecked();
    await opt.check();
    await section.getByRole("button",{name:"Cancel"}).click();
    await renew.click();
    await expect(opt).not.toBeChecked();
    await expect(section).toContainText(/I authorize USD\s*35\.00 each period/);
    await expect(section).not.toContainText("GHS");
    await expect(section).toContainText("I must confirm a new checkout");
    await opt.check();
    const response=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith("/usd-checkout"));
    await section.getByRole("button",{name:"Confirm and continue to Paystack"}).click();
    expect((await response).status()).toBe(409);
    expect(mutations.at(-1)?.body).toEqual({quote_id:"11111111-1111-1111-1111-111111111111",renew_team:true});
  } finally { await context.close(); }
});

test("Approved Custom price requires separate settlement confirmation",async ({browser})=>{
  const site="https://127.0.0.1:3215";
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  try {
    await context.addCookies([{name:"hookstride_web_session",value:signedFixtureCookie("whrctl_billing_usd_owner_fixture_only"),url:site,httpOnly:true}]);
    const page=await context.newPage();
    const id="11111111-1111-1111-1111-111111111111";
    const offer={id,version:1,usd_cents:25000,event_units:1200000,retention_days:120,project_limit:14,period_days:30};
    let sent=0;
    await page.route("**/billing/usd-quote",route=>route.fulfill({json:route.request().method()==="GET"
      ? {...liveUsdOffers(),custom_offers:[offer]}
      : {quote_id:id,plan_code:"custom",custom_terms:offer,list_currency:"USD",list_amount_minor:25000,
        currency:"GHS",amount_minor:297525,monthly_event_quota:1200000,expires_at:new Date(Date.now()+600000).toISOString()}}));
    await page.route("**/billing/usd-checkout",route=>{
      expect(route.request().postDataJSON()).toEqual({quote_id:id});
      sent++;
      return route.fulfill({status:409,json:{}});
    });
    await page.goto(site+"/dashboard?mode=production&section=billing");
    await page.getByText("Configure Custom",{exact:true}).click();
    await page.getByText("Review Custom price").click();
    await expect(page.getByText(/One payment of USD\s*250\.00/)).toBeVisible();
    expect(sent).toBe(0);
    await page.getByText("Confirm Custom checkout").click();
    await expect(page.getByText(/Checkout unconfirmed/)).toBeVisible();
    expect(sent).toBe(1);
  } finally {await context.close();}
});

test("Seven-day Custom retains the 100 dollar price through checkout",async ({browser})=>{
  const site="https://127.0.0.1:3215";
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  try {
    await context.addCookies([{name:"hookstride_web_session",value:signedFixtureCookie("whrctl_billing_usd_owner_fixture_only"),url:site,httpOnly:true}]);
    const page=await context.newPage();
    const id="11111111-1111-1111-1111-111111111111";
    let attempts=0;
    await page.route("**/billing/pricing-preview",route=>route.fulfill({json:{
      ...route.request().postDataJSON(),amount_cents:10000,quote:"test",currency:"USD",
      payment_available:false,commercial_review_required:true}}));
    await page.route("**/billing/usd-quote",route=>{
      if(route.request().method()==="GET") return route.fulfill({json:liveUsdOffers()});
      expect(route.request().postDataJSON().configuration.retention_days).toBe(7);
      return route.fulfill({json:{quote_id:id,plan_code:"custom",list_currency:"USD",list_amount_minor:10000,
        custom_terms:{id,version:1,usd_cents:10000,event_units:1000000,retention_days:7,project_limit:10,period_days:30},
        currency:"GHS",amount_minor:119010,monthly_event_quota:1000000,expires_at:new Date(Date.now()+600000).toISOString()}});
    });
    await page.route("**/billing/usd-checkout",route=>{
      attempts++;expect(route.request().postDataJSON()).toEqual({quote_id:id});
      return route.fulfill({status:409,json:{}});
    });
    await page.goto(site+"/dashboard?mode=production&section=billing");
    const card=page.getByRole("region",{name:"Custom plan"});
    await card.getByText("Configure Custom").click();
    await card.getByLabel("Retention (days)").selectOption("7");
    await card.getByText("Calculate estimate").click();
    await card.getByText("Review Custom price").click();
    await expect(card).toContainText("7 days of history");
    await expect(card).toContainText(/USD\s*100.00 for 30 days/);
    expect(attempts).toBe(0);
    await card.getByText("Confirm Custom checkout").click();
    await expect(card.getByText(/Checkout unconfirmed/)).toBeVisible();
    expect(attempts).toBe(1);
  } finally {await context.close();}
});

test("signed-in dashboard opens the real Production inventory by default; explicit Testing stays isolated", async ({page,context}) => {
  await context.addCookies([{name:"hookstride_web_session",value:signedFixtureCookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const workspaceId="22222222-2222-2222-2222-222222222222", production="11111111-1111-1111-1111-111111111111";
  const reads:string[]=[];
  const identity={user:{id:"70ab5928-40d4-4d30-8f20-9f75851fc912",public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"entry@example.invalid"},
    memberships:[{account_id:workspaceId,account_name:"Entry workspace",role:"owner"}],capabilities:{}};
  const project={id:production,name:"Production fixture",slug:"production-fixture",account_id:workspaceId,role:"owner",environment:"production",is_active:true};
  await page.route("**/api/**",route=>{
    const url=new URL(route.request().url());
    reads.push(url.pathname+url.search);
    if(url.pathname==="/api/dashboard/live"){
      if(!url.searchParams.has("section"))return route.fulfill({json:{...identity,projects:[project]}});
      return route.fulfill({json:{usage:{allowance:{effective_plan:"free",event_quota:50000,events_remaining:50000}},metrics:null}});
    }
    if(url.pathname==="/api/dashboard/testing"){
      if(url.searchParams.get("section")==="workspaces")return route.fulfill({json:{...identity,projects:[]}});
      return route.fulfill({json:{projects:[],limit:2}});
    }
    return route.fulfill({status:404,json:{}});
  });
  await page.goto("/dashboard");
  await expect(page.getByRole("button",{name:"Production",exact:true})).toBeVisible();
  await expect.poll(()=>reads.some(path=>path==="/api/dashboard/live")).toBe(true);
  expect(reads.some(path=>path.startsWith("/api/dashboard/testing"))).toBe(false);
  for (const section of ["workspace","account"]) {
    await page.goto("/dashboard?mode=production&section="+section);
    await expect(page.locator(".hs-dashboard main")).toBeVisible();
    expect(await page.evaluate(()=>Object.keys(localStorage).filter(key=>key.includes("dashboard.preview")))).toEqual([]);
  }
  // A fresh page isolates the next document's requests from any in-flight
  // Production reads that were cancelled while navigating away.
  await page.close();
  const testingPage=await context.newPage();
  const testingReads:string[]=[];
  await testingPage.route("**/api/**",route=>{
    const url=new URL(route.request().url());
    testingReads.push(url.pathname+url.search);
    return route.fulfill({json:{projects:[],limit:2}});
  });
  await testingPage.goto("/dashboard?mode=testing&section=overview");
  await expect(testingPage.getByRole("button",{name:"Testing",exact:true})).toBeVisible();
  await expect(testingPage.getByRole("heading",{name:"Delivery Overview & Telemetry",exact:true})).toBeVisible();
  expect(testingReads.some(path=>path.startsWith("/api/dashboard/live"))).toBe(false);
  await testingPage.close();
});
