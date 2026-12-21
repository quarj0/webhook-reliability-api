import { test, expect, type Page } from '@playwright/test';
import { NATIVE_SOURCE_GROUPS } from "../../src/components/new-dashboard/native-source-catalog";

test.use({ baseURL: 'http://127.0.0.1:3214' });

const sourceCatalogPath = '/api/public-source-catalog';
const isCatalogRead = (request: import('@playwright/test').Request) =>
  request.method() === 'GET' && new URL(request.url()).pathname === sourceCatalogPath;

import { INITIAL_ENDPOINTS, INITIAL_PROJECTS } from "../../src/components/new-dashboard/dashboard-preview-data";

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
  if (mobile) await page.getByRole('button', { name: 'Open navigation menu', exact: true }).click();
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

async function assertResponsiveGeometry(page: Page) {
  const failures = await page.locator('.hs-dashboard-toolbar').evaluate(header => {
    const viewport = document.documentElement.clientWidth;
    const main = document.querySelector('main');
    const issues: string[] = [];
    if (document.documentElement.scrollWidth > viewport + 1) issues.push('document overflows');
    if (main && main.scrollWidth > main.clientWidth + 1) issues.push('main overflows');
    const headerRect = header.getBoundingClientRect();
    const elements = [...header.querySelectorAll('button, .hs-toolbar-heading')]
      .filter(element => element.getBoundingClientRect().width > 0);
    for (const element of elements) {
      const rect = element.getBoundingClientRect();
      const name = element.getAttribute('aria-label') || 'page heading';
      if (rect.left < headerRect.left - 1 || rect.right > headerRect.right + 1) issues.push(name + ' outside header');
      if (element.tagName === 'BUTTON' && (rect.width < 43 || rect.height < 43)) issues.push(name + ' undersized');
    }
    for (let i = 0; i < elements.length; i++) {
      for (let j = i + 1; j < elements.length; j++) {
        const a = elements[i].getBoundingClientRect(), b = elements[j].getBoundingClientRect();
        if (Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 &&
            Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1) {
          issues.push('toolbar controls overlap');
        }
      }
    }
    return issues;
  });
  expect(failures).toEqual([]);
}

const responsiveViewports = [
  ['small phone', {width:320,height:720}, true],
  ['phone', {width:390,height:844}, true],
  ['large phone', {width:430,height:932}, true],
  ['small tablet', {width:640,height:900}, true],
  ['tablet', {width:778,height:653}, true],
  ['wide tablet', {width:1023,height:768}, true],
  ['compact desktop', {width:1024,height:768}, false],
  ['desktop', {width:1366,height:768}, false],
] as const;

for (const [name, viewport, mobile] of responsiveViewports) {
  test(name + ': every screen renders with separated cards and no legacy API requests', async ({ page }) => {
    await page.setViewportSize(viewport);
    const legacyRequests: string[] = [];
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/api/**', async route => {
      if (!isCatalogRead(route.request())) legacyRequests.push(route.request().url());
      await route.abort();
    });
    await page.goto('/dashboard');
    // The hydration placeholder also has .hs-dashboard; wait for the actual view.
    await expect(page.getByRole('heading', { name: 'Delivery Overview & Telemetry', exact: true })).toBeVisible();
    expect(errors).toEqual([]);
    for (const [nav, heading] of screens) {
      await navigate(page, nav, mobile);
      await expect(page.getByRole('heading', { name: heading, exact:true })).toBeVisible();
      expect(errors, `Runtime errors after opening ${nav}`).toEqual([]);
      await assertCardSpacing(page);
      await assertResponsiveGeometry(page);
    }
    expect(legacyRequests).toEqual([]);
    expect(errors).toEqual([]);
  });
}

test('testing resources remain isolated by project and environment', async ({ page }) => {
  await page.setViewportSize({width:1366,height:768});
  const requests: string[] = [];
  await page.route('**/api/**', async route => { if (!isCatalogRead(route.request())) requests.push(route.request().url()); await route.abort(); });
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

test('project IDs and masked preview signing secrets can be copied without revealing or rotating',async({page,context})=>{
  await context.grantPermissions(['clipboard-read','clipboard-write'],{origin:'http://127.0.0.1:3214'});
  await page.setViewportSize({width:390,height:844});
  await page.goto('/dashboard');
  await navigate(page,'Projects',true);
  const projectId=await page.getByText('proj_checkout_prod',{exact:true}).textContent();
  await page.getByRole('button',{name:'Copy project ID for Checkout Core',exact:true}).click();
  await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(projectId);
  await navigate(page,'Destinations',true);
  const password=page.getByText('HMAC Signing Secret',{exact:true}).first().locator('../..');
  await expect(password.getByTitle('Toggle Secret Visibility')).toBeVisible();
  await expect(password.getByTitle('Rotate Signing Secret')).toBeVisible();
  const mask=password.getByText(/^whsec_•+$/);
  await expect(mask).toBeVisible();
  await password.getByRole('button',{name:'Copy Signing Secret',exact:true}).click();
  await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe('whsec_8f9a2b3c4d5e6f7a8b9c0d1e2f3a4b5c');
  await expect(mask).toBeVisible();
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
  await dialog.getByRole('checkbox',{name:/events:replay/}).check();
  await dialog.getByRole('button',{name:'Done',exact:true}).click();
  await dialog.getByLabel('Expiration',{exact:true}).selectOption('never');
  await dialog.getByRole('button',{name:'Generate Secret Key'}).click();
  const secret=page.getByTestId('one-time-api-key');
  await expect(secret).toHaveText(/^hs_test_[0-9a-f]{48}$/);
  const original=await secret.textContent();
  await page.getByRole('button',{name:'Dismiss secret banner'}).click();
  await expect(secret).toHaveCount(0);
  const row=page.getByRole('row').filter({hasText:'Preview worker'});
  await expect(row).toContainText('Replay failed or historical events');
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
  await dialog.getByRole('button',{name:'Source',exact:true}).click();
  await dialog.getByRole('option',{name:'GitHub Release Events',exact:true}).click();
  await dialog.getByRole('button',{name:'Destination',exact:true}).click();
  await dialog.getByRole('option',{name:'Ledger & Payout Worker',exact:true}).click();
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

test('Polling Stream previews the automatic group without registering an HTTP destination', async ({ page }) => {
  await page.setViewportSize({width:390,height:680});
  const writes: string[] = [];
  await page.route('**/api/**', async route => {
    if (route.request().method() !== 'GET') writes.push(route.request().url());
    await route.abort();
  });
  await page.goto('/dashboard');
  await navigate(page,'Destinations',true);
  const open = page.getByRole('button',{name:'Register Destination',exact:true});
  const dialog = page.getByRole('dialog',{name:'Register Outbound Destination'});
  const push = dialog.getByRole('radio',{name:'HTTP Push',exact:true});
  const pull = dialog.getByRole('radio',{name:'Polling Stream',exact:true});
  const create = dialog.getByRole('button',{name:'Create Destination',exact:true});
  const receiver = dialog.getByLabel('HTTPS Receiver URL');
  await open.click();
  await expect(push).toBeChecked();
  await dialog.getByLabel('Destination Name').fill('Warehouse Receiver');
  await receiver.fill('https://receiver.example.invalid/orders');
  await pull.check();
  await expect(pull).toBeChecked();
  await expect(dialog.getByRole('status')).toContainText('default consumer group');
  await expect(receiver).toHaveCount(0);
  await expect(create).toBeDisabled();
  // Submission must be guarded in the handler as well as in the button.
  await dialog.evaluate((form: HTMLFormElement) => form.requestSubmit());
  await expect(dialog).toBeVisible();
  await expect(page.getByRole('heading',{name:'Warehouse Receiver',exact:true})).toHaveCount(0);
  await push.check();
  await expect(receiver).toHaveValue('https://receiver.example.invalid/orders');
  await create.click();
  await expect(page.getByRole('heading',{name:'Warehouse Receiver',exact:true})).toBeVisible();

  await open.click();
  await pull.check();
  await dialog.getByRole('button',{name:'Cancel',exact:true}).click();
  await open.click();
  await expect(push).toBeChecked();
  expect(writes).toEqual([]);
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
  await expect(page.getByRole('heading',{name:'Production Only',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Checkout Core',exact:true})).toHaveCount(0);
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
  await page.getByRole('button',{name:'Target Destination',exact:true}).click();
  await page.getByRole('option',{name:INITIAL_ENDPOINTS.find(endpoint => endpoint.id === 'ep_01')!.name,exact:true}).click();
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
  await expect(page.getByRole('button',{name:/^Auto-Replay:/})).toHaveCount(0);
  await expect(page.locator('[data-plan-upgrade="automatic_replay"]').first().getByRole('link',{name:'View upgrade options'})).toBeVisible();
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
  const workspaceTitle=page.getByTestId('sidebar-workspace-name');
  const originalName=await workspaceTitle.innerText();
  await page.getByLabel('Workspace Name',{exact:true}).fill('Testing organization');
  await expect(workspaceTitle).toHaveText(originalName);
  await page.getByRole('button',{name:'Save',exact:true}).click();
  await expect(workspaceTitle).toHaveText('Testing organization');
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
  await expect(workspaceTitle).toHaveText('Workspace');
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByLabel('Workspace Name',{exact:true})).toHaveValue('Testing organization');
  await page.reload();
  await expect(workspaceTitle).toHaveText('Testing organization');
  await navigate(page,'Account Settings');
  await expect(page.getByLabel('Full Name',{exact:true})).toHaveValue('Testing profile');
  await expect(page.getByText('testing-profile@example.invalid',{exact:true}).first()).toBeVisible();
});

test('mobile navigation shows the saved workspace name without hiding the close button', async ({page}) => {
  await page.setViewportSize({width:320,height:700});
  await page.goto('/dashboard');
  await navigate(page,'Workspace & Team',true);
  const name='Subscription Operations and Reliability Engineering Workspace';
  await page.getByLabel('Workspace Name',{exact:true}).fill(name);
  await page.getByRole('button',{name:'Save',exact:true}).click();
  await page.getByRole('button',{name:'Open navigation menu',exact:true}).click();
  const title=page.locator('aside:visible').getByTestId('sidebar-workspace-name');
  const close=page.getByRole('button',{name:'Close navigation menu',exact:true});
  await expect(title).toHaveText(name);
  await expect(title).toHaveAttribute('title',name);
  await expect(close).toBeVisible();
  const titleBox=(await title.boundingBox())!;
  const closeBox=(await close.boundingBox())!;
  expect(titleBox.x+titleBox.width).toBeLessThanOrEqual(closeBox.x+1);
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

for (const [name, viewport, mobile] of responsiveViewports) {
  test('production '+name+': all screens render independently without live resource requests', async ({page}) => {
    await page.setViewportSize(viewport);
    const errors:string[]=[];
    const requests:string[]=[];
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/api/**',async route=>{if (!isCatalogRead(route.request())) requests.push(route.request().url());await route.abort();});
    await page.goto('/dashboard');
    if(mobile)await page.getByRole('button',{name:'Open navigation menu',exact:true}).click();
    await page.getByRole('button',{name:'Production',exact:true}).click();
    await navigate(page,'Projects',mobile);
    await page.getByRole('button',{name:'New Project',exact:true}).click();
    await page.getByPlaceholder('e.g. Checkout Core EU').fill('Production acceptance');
    await page.getByRole('button',{name:'Provision Project'}).click();
    for(const [nav,heading] of screens){
      await navigate(page,nav,mobile);
      await expect(page.getByRole('heading',{name:heading,exact:true})).toBeVisible();
      await assertCardSpacing(page);
      await assertResponsiveGeometry(page);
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

test('tablet toolbar separates the project and Test badge while shortcuts stay usable', async ({ page }) => {
  await page.setViewportSize({ width: 778, height: 653 });
  await page.goto('/dashboard');
  const toolbar = page.locator('.hs-dashboard-toolbar');
  await toolbar.getByRole('button', { name: 'Open navigation menu', exact: true }).click();
  await page.locator('aside:visible select').selectOption('proj_billing_sync');
  await page.getByRole('button', { name: 'Close navigation menu', exact: true }).click();
  await expect(toolbar.locator('.hs-toolbar-project')).toHaveText('subscription-ledger');
  await expect(toolbar.getByRole('button', { name: 'Open navigation menu for Testing' })).toBeVisible();
  await assertResponsiveGeometry(page);

  await toolbar.getByRole('button', { name: 'Search event logs' }).press('Enter');
  await expect(page.getByRole('heading', { name: 'Delivery Inspector', exact: true })).toBeVisible();
  await toolbar.getByRole('button', { name: 'Send Test Event' }).press('Enter');
  await expect(page.getByRole('heading', { name: 'Interactive Test Webhook Studio', exact: true })).toBeVisible();
  await navigate(page, 'Account Settings', true);
  await expect(page.getByRole('heading', { name: 'Personal Account, Email & Deletion', exact: true })).toBeVisible();
  await assertResponsiveGeometry(page);
});

test('the sign-out icon replaces the email and exits preview without a logout request', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  const signOuts: string[] = [];
  await page.route('**/api/auth/logout', route => {
    signOuts.push(route.request().method());
    return route.abort();
  });
  await page.goto('/dashboard');
  const toolbar = page.locator('.hs-dashboard-toolbar');
  await expect(toolbar).not.toContainText('@');
  await expect(toolbar.getByRole('button', { name: 'Account Settings' })).toHaveCount(0);
  const signOut = toolbar.getByRole('button', { name: 'Sign out' });
  await expect(signOut).toHaveText('');
  await assertResponsiveGeometry(page);
  await signOut.press('Enter');
  await expect(page).toHaveURL(/\/login$/);
  expect(signOuts).toEqual([]);
});

test('Testing falls back to the bundled 102-source catalog without live writes', async ({page}) => {
  const native = NATIVE_SOURCE_GROUPS.flatMap(group => group.providers.map(([slug,name]) => ({slug,name})));
  expect(new Set(native.map(({slug}) => slug)).size).toBe(102);
  const providers = [...native.map(({name}) => name), 'Medusa Store (demo)'];
  const groups = [...NATIVE_SOURCE_GROUPS.map(group => group.label), 'Additional simulations'];
  const requests: string[] = [];
  await page.route('**/api/**', async route => { if (!isCatalogRead(route.request())) requests.push(route.request().url()); await route.abort(); });
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard');
  await navigate(page, 'Inbound Sources');
  await page.getByRole('button',{name:'New Source', exact:true}).click();
  await page.getByRole('button',{name:'Provider'}).click();
  const sourceProviders = page.getByRole('listbox',{name:'Provider'});
  expect(await sourceProviders.getByRole('option').evaluateAll(options =>
    options.map(option => (option as HTMLButtonElement).value))).toEqual(providers);
  expect(await sourceProviders.getByRole('group').evaluateAll(items =>
    items.map(item => item.getAttribute('aria-label')))).toEqual(groups);
  await expect(sourceProviders.getByRole('option',{name:'Flutterwave',exact:true})).toHaveCount(1);
  await expect(sourceProviders.getByRole('option',{name:'Razorpay',exact:true})).toHaveCount(1);
  for (const name of ['Checkout.com', 'Sumsub', 'GitBucket', 'Medusa Cloud', 'Medusa Store', 'Meta', 'WhatsApp Business']) {
    await expect(sourceProviders.getByRole('option',{name,exact:true})).toHaveCount(1);
  }
  await sourceProviders.getByRole('option',{name:'Flutterwave',exact:true}).click();
  await expect(page.getByText('Simulated in Testing. See the Source Catalog for verification details.')).toBeVisible();
  await page.getByLabel('Source Display Name').fill('Flutterwave sandbox source');
  await page.getByRole('button',{name:'Provision Source URL'}).click();
  await expect(page.getByText('Flutterwave sandbox source',{exact:true})).toBeVisible();
  await expect(page.getByRole('row').filter({hasText:'Flutterwave sandbox source'})).toContainText('Verif-Hash');
  await page.getByRole('button',{name:'Add 104 Sample Sources'}).click();
  const providerFilterLabels = await page.getByRole('button').evaluateAll(buttons => buttons.map(button => button.textContent?.trim() ?? ''));
  const providerFilters = new Set(providerFilterLabels.map(label => label.replace(/ \([0-9]+\)$/, '')));
  const display = { 'Medusa Store (demo)': 'Medusa Store', 'Meta (Facebook / Instagram / Messenger)': 'Meta', 'WhatsApp Business (Meta)': 'WhatsApp Business' };
  expect(providers.filter(provider => !providerFilters.has(display[provider as keyof typeof display] ?? provider))).toEqual([]);
  await page.getByRole('button',{name:'Remove Sample Sources'}).click();
  await expect(page.getByText('Flutterwave sandbox source',{exact:true})).toBeVisible();

  await navigate(page, 'Test Webhook Studio');
  const studioProvider = page.getByRole('button',{name:'Originating Source'});
  await studioProvider.click();
  const studioProviders = page.getByRole('listbox',{name:'Originating Source'});
  expect(await studioProviders.getByRole('option').evaluateAll(options =>
    options.map(option => (option as HTMLButtonElement).value))).toEqual([...providers, 'Internal']);
  for (const name of ['Medusa Store', 'Meta', 'WhatsApp Business']) await expect(studioProviders.getByRole('option',{name,exact:true})).toHaveCount(1);
  await studioProviders.getByRole('option',{name:'Medusa Cloud',exact:true}).click();
  await expect(studioProvider).toHaveText('Medusa Cloud');
  await expect(page.getByText('No network delivery or provider signature verification takes place in this simulation.')).toBeVisible();
  await page.getByRole('button',{name:'Dispatch Signed Test Event'}).click();
  await expect(page.getByRole('button',{name:'Replay Event',exact:true})).toBeVisible();
  expect(requests).toEqual([]);
});

test('Production preview offers a searchable read-only source catalog', async ({page}) => {
  await page.setViewportSize({width:390,height:680});
  const writes:string[] = [];
  await page.route('**/api/**', route => {
    if (route.request().method() !== 'GET') writes.push(route.request().url());
    return route.abort();
  });
  await page.goto('/dashboard?mode=production&section=projects');
  await page.getByRole('button',{name:'New Project',exact:true}).click();
  await page.getByPlaceholder('e.g. Checkout Core EU').fill('Catalog Preview');
  await page.getByRole('button',{name:'Provision Project'}).click();
  await navigate(page,'Inbound Sources',true);
  const catalogButton = page.getByRole('button',{name:'Source Catalog'});
  await catalogButton.click();
  const catalog = page.getByRole('dialog',{name:'Incoming Source Catalog'});
  await expect(catalog.getByRole('listitem')).toHaveCount(102);
  await catalog.getByRole('searchbox').fill('Razorpay');
  await expect(catalog.getByRole('listitem')).toHaveCount(1);
  await expect(catalog.getByRole('listitem')).toContainText('Not available');
  await catalog.getByRole('searchbox').fill('Shopify');
  await expect(catalog.getByRole('listitem')).toHaveCount(1);
  await expect(catalog.getByRole('listitem')).toContainText('Project-dependent');
  await page.keyboard.press('Escape');
  await expect(catalogButton).toBeFocused();
  await expect(page.getByRole('button',{name:'New Source',exact:true})).toBeDisabled();
  expect(writes).toEqual([]);
});

test('both modes discover providers from the backend catalog without enabling live setup', async ({page}) => {
  const writes: string[] = [];
  const catalogMethods: string[] = [];
  let useMalformedCatalog = false;
  await page.route('**/api/**', route => {
    if (isCatalogRead(route.request())) {
      catalogMethods.push(route.request().method());
      return route.fulfill({json: useMalformedCatalog ? {sources: [{slug: 'new_provider'}]} : {sources: [{
        slug: 'new_provider', display_name: 'New Provider', category: 'new_category',
        scheme: 'shared_secret_header', signature_header: 'X-New-Signature', verified: true,
      }, {
        slug: 'medusa_cloud', display_name: 'Medusa', category: 'commerce',
        scheme: 'shared_secret_header', signature_header: 'X-Fake-Medusa-Header', verified: true,
      }, {
        slug: 'gitbucket', display_name: 'GitBucket Server', category: 'developer',
        scheme: 'shared_secret_header', signature_header: 'X-Fake-GitBucket-Header', verified: true,
      }]}});
    }
    if (route.request().method() !== 'GET') writes.push(route.request().url());
    return route.abort();
  });
  await page.setViewportSize({width:1366,height:768});
  await page.goto('/dashboard?mode=testing&section=sources');
  await page.getByRole('button',{name:'New Source',exact:true}).click();
  await page.getByRole('button',{name:'Provider'}).click();
  const choices = page.getByRole('listbox',{name:'Provider'});
  await expect(choices.getByRole('option',{name:'New Provider', exact:true})).toBeVisible();
  await expect(choices.getByRole('option',{name:'Medusa Cloud', exact:true})).toHaveCount(1);
  await expect(choices.getByRole('option',{name:'Medusa Store', exact:true})).toHaveCount(1);
  await expect(choices.getByRole('option',{name:/GitBucket/})).toHaveCount(1);
  await expect(choices.getByRole('option',{name:'GitBucket', exact:true})).toBeVisible();
  await expect(choices.getByRole('option',{name:/X-New-Signature|X-Fake-/})).toHaveCount(0);
  await expect(choices.getByRole('option',{name:/Razorpay/})).toHaveCount(0);
  await choices.getByRole('option',{name:/New Provider/}).click();
  await page.getByLabel('Source Display Name').fill('Automatically discovered');
  await page.getByRole('button',{name:'Provision Source URL'}).click();
  await expect(page.getByRole('row').filter({hasText:'Automatically discovered'})).toContainText('X-New-Signature');
  await navigate(page,'Test Webhook Studio');
  await page.getByRole('button',{name:'Originating Source'}).click();
  await expect(page.getByRole('option',{name:'New Provider',exact:true})).toBeVisible();
  await expect(page.getByRole('option',{name:'Medusa Cloud',exact:true})).toBeVisible();
  await expect(page.getByRole('option',{name:'Medusa Store',exact:true})).toBeVisible();
  await expect(page.getByRole('option',{name:/GitBucket/})).toHaveCount(1);

  await page.goto('/dashboard?mode=production&section=projects');
  await page.getByRole('button',{name:'New Project',exact:true}).click();
  await page.getByPlaceholder('e.g. Checkout Core EU').fill('Catalog Preview');
  await page.getByRole('button',{name:'Provision Project'}).click();
  await navigate(page,'Inbound Sources');
  await page.getByRole('button',{name:'Source Catalog'}).click();
  const dialog = page.getByRole('dialog',{name:'Incoming Source Catalog'});
  await expect(dialog.getByRole('listitem')).toHaveCount(3);
  await expect(dialog.getByRole('listitem').filter({hasText:'New Provider'})).toContainText('X-New-Signature');
  await expect(dialog.getByRole('listitem').filter({hasText:'Medusa Cloud'})).toContainText('Not available');
  await expect(dialog.getByRole('listitem').filter({hasText:'GitBucket'})).toContainText('Not available');
  await expect(page.getByRole('button',{name:'New Source',exact:true})).toBeDisabled();

  useMalformedCatalog = true;
  await page.reload();
  await page.getByRole('button',{name:'Source Catalog'}).click();
  await expect(dialog.getByRole('listitem')).toHaveCount(102);
  await expect(dialog.getByText(/Showing the bundled catalog/)).toBeVisible();
  expect(catalogMethods.length).toBeGreaterThanOrEqual(3);
  expect(writes).toEqual([]);
});

for (const viewport of [{width:1366,height:647},{width:390,height:680},{width:320,height:480}]) {
  test(`long selectors scroll inside the screen or dialog at ${viewport.width}×${viewport.height}`, async ({page}) => {
    await page.setViewportSize(viewport);
    await page.goto('/dashboard');
    const compactMenu = async (label: string) => {
      const list = page.getByRole('listbox',{name:label,exact:true});
      await expect(list).toBeVisible();
      const metrics = await list.evaluate(menu => {
        const rect = menu.getBoundingClientRect();
        const dialog = menu.closest('[role="dialog"]')?.getBoundingClientRect();
        return {
          height:rect.height, scrollHeight:menu.scrollHeight,
          fits:rect.left>=0 && rect.right<=innerWidth && rect.top>=Math.max(0,dialog?.top??0) && rect.bottom<=Math.min(innerHeight,dialog?.bottom??innerHeight),
        };
      });
      expect(metrics.fits).toBe(true);
      expect(metrics.height).toBeLessThanOrEqual(192);
      expect(metrics.height).toBeGreaterThan(40);
      expect(metrics.scrollHeight).toBeGreaterThan(metrics.height);
      return list;
    };
    await navigate(page,'Test Webhook Studio',viewport.width<1024);
    const studio=page.getByRole('button',{name:'Originating Source',exact:true});
    await studio.press('ArrowDown');
    await compactMenu('Originating Source');
    await page.keyboard.press('End');
    await expect(page.getByRole('option',{name:'Internal Outbound API'})).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(studio).toHaveText('Internal Outbound API');

    await navigate(page,'Inbound Sources',viewport.width<1024);
    await page.getByRole('button',{name:'New Source',exact:true}).click();
    const provider=page.getByRole('button',{name:'Provider'});
    await provider.click();
    await compactMenu('Provider');
    await page.keyboard.press('Escape');
    await expect(provider).toBeFocused();
    await expect(page.getByRole('listbox')).toHaveCount(0);
    await provider.press('ArrowDown');
    await page.keyboard.type('clerk');
    await expect(page.getByRole('option',{name:"Clerk", exact:true})).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(provider).toHaveText("Clerk");
    await provider.press('ArrowDown');
    await page.keyboard.press('Tab');
    await expect(page.getByLabel('Source Display Name')).toBeFocused();
    await expect(page.getByRole('listbox')).toHaveCount(0);
    await page.getByRole('button',{name:'Cancel',exact:true}).click();

    await page.getByRole('button',{name:'Add 104 Sample Sources'}).click();
    await page.getByRole('button',{name:'Add Connection'}).click();
    const dialog=page.getByRole('dialog',{name:'Create Connection'});
    const source=dialog.getByRole('button',{name:'Source',exact:true});
    await source.click();
    const list=await compactMenu('Source');
    expect(await list.getByRole('option').count()).toBeGreaterThanOrEqual(100);
    const dialogScroll=await dialog.evaluate(element => element.scrollTop);
    await list.hover();
    await page.mouse.wheel(0,450);
    await expect.poll(() => list.evaluate(element => element.scrollTop)).toBeGreaterThan(0);
    expect(await dialog.evaluate(element => element.scrollTop)).toEqual(dialogScroll);
    const last=list.getByRole('option').last();
    const lastName=await last.innerText();
    await page.keyboard.press('End');
    await expect(last).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(source).toHaveText(lastName);
  });
}

for (const width of [320, 1366]) {
  test(`workspace invitation controls have visible spacing at ${width}px`, async ({page}) => {
    await page.setViewportSize({width,height:780});
    await page.goto('/dashboard');
    await navigate(page,'Projects',width<1024);
    await expect(page.getByText('Project Setup',{exact:true}).first()).toBeVisible();
    await navigate(page,'Workspace & Team',width<1024);
    await expect(page.getByText('Webhook Delivery',{exact:true})).toBeVisible();
    const form=page.locator('form').filter({has:page.getByRole('button',{name:'Send Workspace Invite'})});
    const input=(await form.getByRole('textbox').boundingBox())!;
    const role=(await form.getByRole('combobox').boundingBox())!;
    const send=(await form.getByRole('button',{name:'Send Workspace Invite'}).boundingBox())!;
    expect(Math.min(role.y,send.y) - input.y - input.height).toBeGreaterThanOrEqual(10);
    const stacked=send.y>=role.y+role.height;
    expect(stacked ? send.y-role.y-role.height : send.x-role.x-role.width).toBeGreaterThanOrEqual(10);
  });
}

for (const width of [320, 1366]) {
  test(`Delivery Inspector filters stay compact with 120 destinations at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await page.addInitScript(({ storageKey, destinations }) => {
      localStorage.setItem('hookstride.dashboard.preview.v2:Testing:destinations',
        JSON.stringify({ [storageKey]: destinations }));
    }, {
      storageKey: 'Testing:' + INITIAL_PROJECTS[0].id,
      destinations: Array.from({ length: 120 }, (_, index) => ({
        ...INITIAL_ENDPOINTS[0],
        id: index === 0 ? INITIAL_ENDPOINTS[0].id : 'receiver-' + index,
        name: 'Receiver ' + String(index + 1).padStart(3, '0'),
      })),
    });
    await page.goto('/dashboard');
    await expect(page.getByRole('heading', { name: 'Delivery Overview & Telemetry', exact: true })).toBeVisible();
    await navigate(page, 'Delivery Inspector', width < 1024);

    const destination = page.getByRole('button', { name: 'Destination', exact: true });
    await destination.press('Space');
    const list = page.getByRole('listbox', { name: 'Destination' });
    await expect(list.getByRole('option')).toHaveCount(121);
    await expect(list.getByRole('option', { name: 'Destination: All' })).toBeFocused();
    const geometry = await list.evaluate(el => ({
      height: el.clientHeight,
      fullHeight: el.scrollHeight,
      right: el.getBoundingClientRect().right,
      viewport: document.documentElement.clientWidth,
    }));
    expect(geometry.height).toBeLessThanOrEqual(154);
    expect(geometry.fullHeight).toBeGreaterThan(geometry.height);
    expect(geometry.right).toBeLessThanOrEqual(geometry.viewport);
    await list.hover();
    await page.mouse.wheel(0, 300);
    await expect.poll(() => list.evaluate(el => el.scrollTop)).toBeGreaterThan(0);
    await page.keyboard.press('End');
    const last = list.getByRole('option', { name: 'Receiver 120' });
    await expect(last).toBeFocused();
    await expect(last).toBeInViewport();
    await page.keyboard.press('Enter');
    await expect(destination).toHaveText('Receiver 120');
    await expect(destination).toBeFocused();
    await expect(list).toHaveCount(0);
    await destination.click();
    await expect(last).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(list).toHaveCount(0);

    for (const label of ['Delivery status', 'HTTP status', 'Source', 'Search scope']) {
      const trigger = page.getByRole('button', { name: label, exact: true });
      await trigger.click();
      const filter = page.getByRole('listbox', { name: label, exact: true });
      await expect(filter).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(filter).toHaveCount(0);
      await expect(trigger).toBeFocused();
    }

    const quick = page.getByText('Quick:', { exact: true });
    const scope = page.getByRole('button', { name: 'Search scope', exact: true });
    const status = page.getByRole('button', { name: 'Delivery status', exact: true });
    if (width >= 1024) {
      expect(Math.abs((await quick.boundingBox())!.x - (await scope.boundingBox())!.x)).toBeLessThan(2);
      expect(Math.abs((await quick.boundingBox())!.y - (await status.boundingBox())!.y)).toBeLessThan(20);
    }
    const query = page.getByPlaceholder(/^Query event IDs/);
    await expect(page.getByRole('button', { name: 'NGN', exact: true })).toHaveCount(0);
    await page.getByRole('button', { name: 'USD', exact: true }).click();
    await expect(query).toHaveValue('USD');
    await page.getByRole('button', { name: '200', exact: true }).click();
    await expect(query).toHaveValue('200');
    await assertResponsiveGeometry(page);
  });
}


test('refresh restores the dashboard section and mode without a soft-switch reload', async ({ page }) => {
  await page.setViewportSize({width:390,height:720});
  await page.goto('/dashboard?keep=yes#keep');
  await page.evaluate(() => { document.body.dataset.navigationProbe = 'unchanged'; });
  await navigate(page, 'Workspace & Team', true);
  const heading = page.getByRole('heading',{name:'Workspace Settings & Collaborators',exact:true});
  await expect(heading).toBeVisible();
  // The active mode button in the toolbar opens the mobile navigation drawer.
  await page.getByRole('button',{name:'Open navigation menu for Testing',exact:true}).click();
  await page.locator('aside:visible').getByRole('button',{name:'Production',exact:true}).click();
  await expect(page.getByRole('button',{name:'Open navigation menu for Production',exact:true})).toBeVisible();
  await expect(page.locator('body')).toHaveAttribute('data-navigation-probe','unchanged');
  const location = new URL(page.url());
  expect(location.searchParams.get('mode')).toBe('production');
  expect(location.searchParams.get('section')).toBe('workspace');
  expect(location.searchParams.get('keep')).toBe('yes');
  expect(location.hash).toBe('#keep');
  await page.reload();
  await expect(heading).toBeVisible();
  await expect(page.getByRole('button',{name:'Open navigation menu for Production',exact:true})).toBeVisible();

  await page.goto('/dashboard?mode=unknown&section=__proto__');
  await expect(page.getByRole('button',{name:'Open navigation menu for Testing',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Delivery Overview & Telemetry',exact:true})).toBeVisible();
});


test('preview full project permission is explicit and mutually exclusive with granular selection', async ({page}) => {
  await page.goto('/dashboard');
  await navigate(page,'API Keys & Security');
  await page.getByRole('button',{name:'Create API Key'}).click();
  const dialog=page.getByRole('dialog',{name:'Create Scoped API Key'});
  await dialog.getByLabel('Key Name').fill('Full access preview');
  await expect(dialog.getByRole('button',{name:'Generate Secret Key'})).toBeDisabled();
  await dialog.getByRole('button',{name:/Permissions \(Scopes\)/}).click();
  const full=dialog.getByRole('checkbox',{name:/Full project access/});
  await full.check();
  await expect(full).toBeChecked();
  await dialog.getByRole('textbox',{name:'Search permissions'}).fill('send webhook');
  await dialog.getByRole('checkbox',{name:/events:write/}).check();
  await dialog.getByRole('textbox',{name:'Search permissions'}).clear();
  await expect(full).not.toBeChecked();
  await full.check();
  await expect(dialog.getByRole('checkbox',{name:/events:write/})).not.toBeChecked();
  await dialog.getByRole('button',{name:'Done',exact:true}).click();
  await dialog.getByRole('button',{name:'Generate Secret Key'}).click();
  const row=page.getByRole('row').filter({hasText:'Full access preview'});
  await expect(row).toContainText('Full project access');
  await expect(row).not.toContainText('Send webhook events');
});
