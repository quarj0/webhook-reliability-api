import { test, expect, type Page } from '@playwright/test';

const screens = [
  ['Overview', 'Delivery Overview & Telemetry'],
  ['Searchable Logs', 'Searchable Event Logs & Inspector'],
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

for (const [name, viewport, mobile] of [
  ['desktop', {width:1366,height:768}, false],
  ['mobile', {width:390,height:844}, true],
] as const) {
  test(name + ': every screen renders with separated cards and no legacy API requests', async ({ page }) => {
    await page.setViewportSize(viewport);
    const legacyRequests: string[] = [];
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/api/**', async route => {
      legacyRequests.push(route.request().url());
      await route.abort();
    });
    await page.goto('/dashboard');
    await expect(page.locator('.hs-dashboard')).toBeVisible();
    for (const [nav, heading] of screens) {
      await navigate(page, nav, mobile);
      await expect(page.getByRole('heading', { name: heading, exact:true })).toBeVisible();
      await assertCardSpacing(page);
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
  await expect(page.getByText('Production preview:',{exact:false})).toBeVisible();
  await expect(page.getByRole('heading', {name:'Inbound Webhook Sources (0)', exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByRole('heading', {name:'Inbound Webhook Sources (4)', exact:true})).toBeVisible();
  await navigate(page,'Test Webhook Studio');
  await page.getByRole('button',{name:'Dispatch Signed Test Event'}).click();
  await expect(page.getByRole('button',{name:'Replay Event',exact:true})).toBeVisible();
  expect(requests).toEqual([]);
});
