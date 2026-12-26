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
  ['Support & Docs', 'AI Troubleshooting & Support Tickets'],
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
    await page.route('**/api/account/authenticator', route => {
      expect(route.request().method()).toBe('GET');
      return route.fulfill({json:{enabled:false,can_enable:true}});
    });
    await page.goto('/dashboard');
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

test('testing resources remain isolated by project and environment', async ({ page }) => {
  await page.setViewportSize({width:1366,height:768});
  const requests: string[] = [];
  await page.route('**/api/**', async route => { requests.push(route.request().url()); await route.abort(); });
  await page.goto('/dashboard');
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
  expect(requests).toEqual([]);
});

test('scoped API keys are created, revealed once, rotated and revoked; production starts empty', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard');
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
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(row).toContainText('Revoked');
});

test('connection create edit and delete update scoped routing inventory', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard');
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
  await page.goto('/dashboard');
  await navigate(page,'Projects');
  await expect(page.getByRole('heading',{name:'Checkout Core',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Subscription Ledger',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByRole('heading',{name:'No projects created in this workspace'})).toBeVisible();
  await page.getByRole('button',{name:'New Project',exact:true}).click();
  await page.getByPlaceholder('e.g. Checkout Core EU').fill('Production Only');
  await page.getByRole('button',{name:'Provision Project'}).click();
  await expect(page.getByRole('heading',{name:'Production Only',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Production Only',exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Production Only',exact:true})).toBeVisible();
  await page.reload();
  await navigate(page,'Projects');
  await expect(page.getByRole('heading',{name:'Checkout Core',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Production Only',exact:true})).toBeVisible();
  await page.getByTitle('Delete Production Only').click();
  const confirmation=page.locator('form').filter({hasText:'production-only'});
  await confirmation.locator('input').fill('production-only');
  await confirmation.getByRole('button',{name:/delete project/i}).click();
  await expect(page.getByRole('heading',{name:'No projects created in this workspace'})).toBeVisible();
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Checkout Core',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Subscription Ledger',exact:true})).toBeVisible();
  await page.reload();
  await navigate(page,'Projects');
  await expect(page.getByRole('heading',{name:'Checkout Core',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByRole('heading',{name:'No projects created in this workspace'})).toBeVisible();
});

test('project configuration stays isolated across projects and environments after reload', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard');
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
  await page.goto('/dashboard');
  await navigate(page,'Routing & Transforms');
  await page.getByLabel('Routing source',{exact:true}).selectOption('src_stripe_primary');
  await page.getByLabel('Routing event type',{exact:true}).fill('payment_intent.succeeded');
  await expect(page.getByRole('heading',{name:'Routing Rule Preview'}).locator('..').locator('..').getByText('Primary Order Fulfillment',{exact:true})).toBeVisible();
  await page.getByLabel('Routing event type',{exact:true}).fill('nonmatching.event');
  await expect(page.getByText('No matching routes.',{exact:true})).toBeVisible();
});

test('automatic recovery processes failed test delivery only after endpoint recovers', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard');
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
  await page.goto('/dashboard');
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
  await page.goto('/dashboard');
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
  await page.goto('/dashboard');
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
  await page.goto('/dashboard');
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
  await page.goto('/dashboard');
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

test('workspace and account profile changes persist independently in both environments', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard');
  await navigate(page,'Workspace & Team');
  await page.getByLabel('Workspace Name',{exact:true}).fill('Testing organization');
  await page.getByRole('button',{name:'Save',exact:true}).click();
  await navigate(page,'Account Settings');
  await page.getByLabel('Full Name',{exact:true}).fill('Testing profile');
  await page.getByRole('button',{name:'Save',exact:true}).click();
  await page.getByPlaceholder('new-address@yourdomain.com').fill('testing-profile@example.invalid');
  await page.getByRole('button',{name:'Send Verification',exact:true}).click();
  const code=(await page.getByTestId('preview-email-code').textContent())!;
  await page.getByLabel('Verification code',{exact:true}).fill(code==='000000'?'111111':'000000');
  await page.getByRole('button',{name:'Verify & Switch',exact:true}).click();
  await expect(page.getByTestId('preview-email-code')).toBeVisible();
  await page.getByLabel('Verification code',{exact:true}).fill(code);
  await page.getByRole('button',{name:'Verify & Switch',exact:true}).click();
  await expect(page.getByTestId('preview-email-code')).toHaveCount(0);
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByLabel('Full Name',{exact:true})).toHaveValue('Preview account');
  await navigate(page,'Workspace & Team');
  await expect(page.getByLabel('Workspace Name',{exact:true})).toHaveValue('Workspace');
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByLabel('Workspace Name',{exact:true})).toHaveValue('Testing organization');
  await page.reload();
  await navigate(page,'Account Settings');
  await expect(page.getByLabel('Full Name',{exact:true})).toHaveValue('Testing profile');
  await expect(page.getByText('testing-profile@example.invalid',{exact:true}).first()).toBeVisible();
});

test('quota usage is shared across projects but not environments', async ({page}) => {
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard');
  const usage=page.getByTestId('account-usage');
  await expect(usage).toBeVisible();
  const stream=page.getByRole('heading',{name:'Live Event Stream',exact:true}).locator('..').locator('..');
  await stream.getByRole('button',{name:'Pause',exact:true}).click();
  const before=await usage.innerText();
  await page.locator('aside select').first().selectOption('proj_billing_sync');
  await expect(usage).toHaveText(before);
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await expect(usage).toHaveText('0 used');
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(usage).toHaveText(before);
});

for (const colorScheme of ['dark','light'] as const)
for (const [name, viewport, mobile] of [
  ['desktop', {width:1366,height:768}, false],
  ['mobile', {width:390,height:844}, true],
  ['compact mobile', {width:320,height:740}, true],
] as const) {
  test('production '+name+' '+colorScheme+': all screens render with only the account MFA status request', async ({page}) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ colorScheme });
    const errors:string[]=[];
    const requests:string[]=[];
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/api/**',async route=>{requests.push(route.request().url());await route.abort();});
    await page.route('**/api/account/authenticator', route => {
      expect(route.request().method()).toBe('GET');
      return route.fulfill({json:{enabled:false,can_enable:true}});
    });
    await page.goto('/dashboard');
    if(mobile)await page.getByRole('button',{name:'Open navigation menu'}).click();
    await page.getByRole('button',{name:'Production',exact:true}).click();
    await navigate(page,'Projects',mobile);
    await page.getByRole('button',{name:'New Project',exact:true}).click();
    await page.getByPlaceholder('e.g. Checkout Core EU').fill('Production acceptance');
    await page.getByRole('button',{name:'Provision Project'}).click();
    for(const [nav,heading] of screens){
      await navigate(page,nav,mobile);
      await expect(page.getByRole('heading',{name:heading,exact:true})).toBeVisible();
      await assertCardSpacing(page);
      await assertThemeAndViewport(page, colorScheme);
    }
    expect(errors).toEqual([]);
    expect(requests).toEqual([]);
  });
}

test('invalid credit quantities do not create billing records and valid local purchases are isolated', async ({page})=>{
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard');
  await page.getByRole('button',{name:'Production',exact:true}).click();
  await navigate(page,'Billing & Quota');
  const amount=page.getByLabel('Custom Credit Amount',{exact:true});
  await amount.fill('4999');
  await expect(page.getByRole('button',{name:/Buy .* Flex Credits/})).toBeDisabled();
  await expect(page.getByText('No payment history yet.',{exact:true})).toBeVisible();
  await amount.fill('25000');
  await page.getByRole('button',{name:/Buy 25,000 Flex Credits/}).click();
  await expect(page.getByRole('row').filter({hasText:'Flex Prepaid Credit Pack'})).toBeVisible();
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByRole('row').filter({hasText:'PREVIEW_FLEX_'})).toHaveCount(0);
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
  await page.goto('/dashboard');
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

  await page.getByRole('button', {name:'Production', exact:true}).click();
  await expect(page.getByText('No payment history yet.')).toBeVisible();
  await page.getByLabel('Custom Credit Amount',{exact:true}).fill('25000');
  await page.getByRole('button',{name:/Buy 25,000 Flex Credits/}).click();
  const row = page.getByRole('row').filter({hasText: 'PREVIEW_FLEX_'});
  await expect(row).toBeVisible();
  await assertNoReceipts();
  await page.getByRole('button', {name:'Testing', exact:true}).click();
  await expect(row).toHaveCount(0);
  await page.getByRole('button', {name:'Production', exact:true}).click();
  // Switching views is still stateful for this page's isolated simulation.
  await expect(row).toBeVisible();

  await page.reload();
  await navigate(page, 'Billing & Quota');
  await page.getByRole('button', {name:'Production', exact:true}).click();
  await expect(page.getByText('No payment history yet.')).toBeVisible();
  await expect(row).toHaveCount(0);
  await assertNoReceipts();
});

test('customer portal test receipt is persistent and only available in Testing',async({page})=>{
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard');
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
  await page.goto('/dashboard');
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
  await page.goto('/dashboard');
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

test('preview email verification rejects the uneven random tail', async ({page}) => {
  // A 32-bit draw above the last complete six-digit bucket must be retried.
  // Keep all other randomness on its normal browser implementation.
  await page.addInitScript(() => {
    const original = crypto.getRandomValues.bind(crypto);
    let draws = 0;
    Object.defineProperty(crypto, 'getRandomValues', {
      configurable: true,
      value: (buffer: ArrayBufferView) => {
        if (buffer instanceof Uint32Array && buffer.length === 1) {
          buffer[0] = draws++ === 0 ? 0xffffffff : Math.floor(2 ** 32 / 900000) * 899999;
          return buffer;
        }
        return original(buffer);
      },
    });
  });
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard');
  await navigate(page,'Account Settings');
  await page.getByPlaceholder('new-address@yourdomain.com').fill('random-tail@example.invalid');
  await page.getByRole('button',{name:'Send Verification',exact:true}).click();
  await expect(page.getByTestId('preview-email-code')).toHaveText('999999');
  await page.getByLabel('Verification code',{exact:true}).fill('999999');
  await page.getByRole('button',{name:'Verify & Switch',exact:true}).click();
  await expect(page.getByTestId('preview-email-code')).toHaveCount(0);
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
  await page.goto('/dashboard');
  await navigate(page,'API Keys & Security',mobile);
  const url = page.url();
  const launch = page.getByRole('button',{name:'Turn on two-step verification'});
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
  await page.goto('/dashboard');
  await navigate(page,'API Keys & Security');
  const card = page.getByText('Backup passkey added 2026-12-21').locator('..');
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
