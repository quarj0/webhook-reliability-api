import { historyRanges } from "../../src/lib/delivery-throughput";
import { createCipheriv, createHash, randomBytes } from 'node:crypto';
import { test, expect } from '@playwright/test';
import { parseAdvancedAnalytics, type AnalyticsWindow } from '../../src/lib/advanced-analytics';
import { parseAnalyticsInventory } from '../../src/lib/analytics-projects';
import { analyticsSnapshot, analyticsProject, analyticsOtherProject, analyticsWorkspace, analyticsDestination } from './advanced-analytics-fixture.mjs';

function cookie(scenario = 'team') {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789';
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', createHash('sha256').update(secret).digest(), iv);
  const body = Buffer.concat([cipher.update(JSON.stringify({version: 1, token: `whrctl_fixture_analytics_${scenario}`, expiresAt: Date.now() + 30 * 60_000}), 'utf8'), cipher.final()]);
  return Buffer.concat([iv, cipher.getAuthTag(), body]).toString('base64url');
}
const headers = (scenario: string) => ({ Cookie: 'hookstride_web_session=' + cookie(scenario) });
const url = (project = analyticsProject, window = '7d') => `/api/dashboard/live?section=advanced-analytics&project=${project}&window=${window}`;

test('validates exact measured receipts, retained ranges and no arbitrary payload fields', () => {
  for (const range of ['1h','24h','7d','30d'] as AnalyticsWindow[]) {
    const good = analyticsSnapshot(analyticsProject, range);
    expect(parseAdvancedAnalytics(good, analyticsProject, range)).toEqual(good);
  }
  const data = analyticsSnapshot();
  expect(parseAdvancedAnalytics(analyticsSnapshot(analyticsProject, '30d', false, 7), analyticsProject, '30d')?.previous).toBeNull();
  expect(parseAdvancedAnalytics(analyticsSnapshot(analyticsProject, '7d', true), analyticsProject, '7d')?.current.latency.end_to_end_ms.p95).toBeNull();
  for (const malformed of [
    {...data,project:analyticsOtherProject}, {...data,environment:'testing'}, {...data,window:'24h'}, {...data,captured_at:'2026-02-30T12:00:00Z'},
    {...data,captured_at:'2026-12-26T12:00:00'}, {...data,secret:'must-not-relay'},
    {...data,current:{...data.current,events:{...data.current.events,accepted:1}}},
    {...data,current:{...data.current,latency:{...data.current.latency,end_to_end_ms:{samples:0,p50:0,p95:0,p99:0}}}},
    {...data,current:{...data.current,latency:{...data.current.latency,end_to_end_ms:{samples:2,p50:50,p95:20,p99:90}}}},
    {...data,current:{...data.current,http_status:[{status:200,count:5}]}},
    {...data,current:{...data.current,failures:[{kind:'untrusted error body',count:1}]}},
    {...data,coverage:{...data.coverage,previous_complete_by_retention:false}},
    {...data,coverage:{...data.coverage,source_unattributed_events:5}},
    {...data,coverage:{...data.coverage,source_unattributed_events:1}},
    {...data,coverage:{...data.coverage,destination_groups:0},destinations:[]},
    {...data,coverage:{...data.coverage,retention_days:7}},
    {...data,coverage:{...data.coverage,source_groups:0},sources:[]},
    {...data,destinations:[{...data.destinations[0],secret:'not-allowed'}]},
    {...data,coverage:{...data.coverage,destination_groups:2},destinations:[data.destinations[0],data.destinations[0]]},
    {...data,retry_trend:[{...data.retry_trend[0],retries:9},...data.retry_trend.slice(1)]},
    {...data,retry_trend:data.retry_trend.slice(0,-1)},
  ]) expect(parseAdvancedAnalytics(malformed, analyticsProject, '7d')).toBeNull();
});

test('analytics inventory requires a real opaque actor and production membership', () => {
  const actor = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
  const project = {id:analyticsProject,account_id:analyticsWorkspace,name:'Project',environment:'production',is_active:true,role:'viewer',workspace_plan_features:{version:1,plan:'team',included:{advanced_analytics:true}}};
  const good = {user:{public_id:actor},memberships:[{account_id:analyticsWorkspace,account_name:'Workspace'}],projects:[project]};
  expect(parseAnalyticsInventory(good)?.projects[0]).toMatchObject({id:analyticsProject,accountId:analyticsWorkspace,workspace:'Workspace',plan:'team',included:true});
  for (const bad of [{...good,user:{id:2}}, {...good,memberships:[]}, {...good,projects:[{...project,environment:'testing'}]}, {...good,projects:[project,project]}]) expect(parseAnalyticsInventory(bad)).toBeNull();
});

test('real BFF rejects anonymous, unsupported parameters, denied plans and cross-project/Testing receipts', async ({request}) => {
  expect((await request.get('/dashboard/analytics',{maxRedirects:0})).headers().location).toMatch(/\/login$/);
  expect((await request.get(url())).status()).toBe(401);
  for (const bad of [url(analyticsProject,'2d'),url()+'&window=7d',url()+'&environment=testing',url()+'&project='+analyticsOtherProject])
    expect((await request.get(bad,{headers:headers('team')})).status()).toBe(400);
  for (const [scenario,status] of [['free',403],['flex',403],['denied',403],['legacy',409],['foreign',404],['testing',503],['norole',403],['malformed',503],['wrongscope',503],['unavailable',503],['bounded',503],['oversized',503],['streamoversized',503]] as const) {
    const response = await request.get(url(),{headers:headers(scenario)});
    expect(response.status(),scenario).toBe(status);
    expect(response.headers()['cache-control']).toContain('no-store');
    const body = await response.json(); expect(body.current).toBeUndefined();
    if (['free','flex','denied'].includes(scenario)) expect(body.code).toBe('PLAN_FEATURE_REQUIRED');
    if (scenario === 'bounded') expect(body.code).toBe('ANALYTICS_WINDOW_TOO_LARGE');
  }
  for (const scenario of ['team','custom','customfree','viewer','contributor']) {
    const response = await request.get(url(),{headers:headers(scenario)});
    expect(response.status(),scenario).toBe(200);
    expect(await response.json()).toEqual(analyticsSnapshot());
  }
});

for (const colorScheme of ['dark','light'] as const) for (const viewport of [{width:1366,height:768},{width:390,height:844},{width:320,height:740}]) {
  test(`actual analytics screen ${colorScheme} ${viewport.width}px renders measured data and scoped switches`, async ({page,context}) => {
    await context.addCookies([{name:'hookstride_web_session',value:cookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
    await page.setViewportSize(viewport); await page.emulateMedia({colorScheme});
    const errors: string[]=[]; page.on('pageerror',e=>errors.push(e.message));
    const requests: string[]=[]; page.on('request',r=>{ if(r.url().includes('/api/dashboard/live?section=advanced-analytics')) requests.push(r.url()); });
    await page.goto('/dashboard?mode=production&section=overview');
    await expect(page.getByText('Total Accepted (24h)', {exact:true}).first()).toBeVisible();
    await expect(page.getByTestId('analytics-report')).toBeVisible();
    expect(requests).toHaveLength(1);
    expect(requests[0]).toContain('window=24h');
    await page.getByRole('button',{name:'90d',exact:true}).click();
    await expect(page.getByTestId('analytics-report')).toBeVisible();
    expect(requests.at(-1)).toContain('window=90d');
    await expect(page.getByRole('link',{name:'Open live delivery analytics'})).toHaveCount(0);
    await page.goto('/dashboard/analytics');
    await expect(page.getByRole('heading',{name:'Advanced delivery analytics'})).toBeVisible();
    const report=page.getByTestId('analytics-report'); await expect(report).toBeVisible();
    await expect(page.getByLabel('Project',{exact:true})).toHaveValue(analyticsProject);
    await expect(page.getByRole('table',{name:'Current latency distribution'})).toContainText('320 ms');
    await expect(page.getByRole('table',{name:'Current HTTP status codes'})).toContainText('429');
    await expect(page.getByRole('table',{name:'Current failure breakdown'})).toContainText('HTTP server errors');
    const retryTable = page.getByRole('table',{name:'Retry trend by UTC interval'});
    await expect(retryTable).toContainText('2');
    const legend = page.getByRole('group',{name:'Retry trend legend'});
    await expect(legend).toBeVisible();
    await expect(legend).toContainText('Exact counts are in the table.');
    await expect(legend).not.toContainText(/Indigo|Amber/i);
    const bars = retryTable.getByRole('row').nth(1).locator('td').last().locator('[aria-hidden="true"] > div > div');
    await expect(bars).toHaveCount(2);
    const swatchColors: string[] = [];
    for (const [index, label] of ['First-attempt completions','Retry completions'].entries()) {
      const swatch = legend.getByText(label,{exact:true}).locator('..').locator('[aria-hidden="true"]');
      await expect(swatch).toBeVisible();
      const fill = await swatch.evaluate(node => getComputedStyle(node).backgroundColor);
      const barFill = await bars.nth(index).evaluate(node => getComputedStyle(node).backgroundColor);
      expect(fill).toBe(barFill);
      expect(fill).not.toBe('rgba(0, 0, 0, 0)');
      swatchColors.push(fill);
    }
    expect(swatchColors[0]).not.toBe(swatchColors[1]);
    await expect(page.getByRole('table',{name:'Destination performance'})).toContainText(analyticsDestination);
    await page.getByRole('button',{name:`Inspect destination ${analyticsDestination}`}).click();
    await expect(page.getByRole('table',{name:'Destination latency distribution'})).toBeVisible();
    await expect(page.getByRole('table',{name:'Source performance'})).toBeVisible();
    await page.getByRole('button',{name:'30d',exact:true}).click();
    await expect(page.getByText('The previous full time range is outside the retained history. Comparison is unavailable.')).toBeVisible();
    await expect(page.getByRole('table',{name:'Previous latency distribution'})).toHaveCount(0);
    const styles=await page.locator('.hs-dashboard').evaluate(root=>({background:getComputedStyle(root).backgroundColor,foreground:getComputedStyle(root).color,overflow:document.documentElement.scrollWidth-document.documentElement.clientWidth,regions:[...root.querySelectorAll('[role=region]')].map(r=>({scroll:r.scrollWidth,width:r.clientWidth,overflow:getComputedStyle(r).overflowX}))}));
    expect(styles.background).toBe(colorScheme==='light'?'rgb(247, 247, 249)':'rgb(9, 9, 11)');
    expect(styles.foreground).not.toBe(styles.background); expect(styles.overflow).toBeLessThanOrEqual(1);
    expect(styles.regions.every(r=>r.scroll<=r.width+1||['auto','scroll'].includes(r.overflow))).toBeTruthy();
    await page.getByLabel('Project',{exact:true}).selectOption(analyticsOtherProject);
    await expect(page.getByText('No recorded HTTP status codes.')).toBeVisible();
    await expect(page.getByRole('table',{name:'Current latency distribution'})).not.toContainText('320 ms');
    await expect(page.getByRole('table',{name:'Current latency distribution'})).toContainText('—');
    expect(requests.some(r=>r.includes(`project=${analyticsOtherProject}`))).toBeTruthy();
    expect(errors).toEqual([]);
  });
}

for (const scenario of ['free','flex','denied','bounded','unavailable'] as const) {
  test(`analytics ${scenario} is honest and never renders unverified data`, async ({page,context}) => {
    await context.addCookies([{name:'hookstride_web_session',value:cookie(scenario),url:'http://127.0.0.1:3213',httpOnly:true}]);
    let requests=0; page.on('request',r=>{if(r.url().includes('/api/dashboard/live?section=advanced-analytics'))requests++;});
    await page.goto('/dashboard/analytics');
    const message = ['free','flex','denied'].includes(scenario) ? 'Advanced analytics is included with Team and Custom.' :
      scenario==='bounded' ? 'This range exceeds the available exact analytics query limit. Choose a shorter range.' : 'Analytics could not be loaded for this time range. Try again.';
    await expect(page.getByText(message,{exact:true})).toBeVisible();
    await expect(page.getByTestId('analytics-report')).toHaveCount(0);
    expect(requests).toBe(1); // authoritative server, never advisory plan-only denial
  });
}

test('an in-flight prior project response cannot replace the newly selected project', async ({page,context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:cookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  let releaseFirst: (()=>void) | undefined;
  const waitForSwitch = new Promise<void>(resolve => { releaseFirst=resolve; });
  let started = false;
  await page.route('**/api/dashboard/live?section=advanced-analytics&**', async route => {
    const project = new URL(route.request().url()).searchParams.get('project');
    if (project === analyticsProject) {
      const response = await route.fetch();
      started = true;
      await waitForSwitch;
      try { await route.fulfill({response}); } catch { /* the old request is aborted by the UI */ }
      return;
    }
    return route.continue();
  });
  try {
    await page.goto('/dashboard/analytics');
    await expect.poll(()=>started).toBe(true);
    await page.getByLabel('Project',{exact:true}).selectOption(analyticsOtherProject);
    await expect(page.getByText('No recorded HTTP status codes.')).toBeVisible();
    releaseFirst?.();
    await expect(page.getByRole('table',{name:'Current latency distribution'})).not.toContainText('320 ms');
    await expect(page.getByLabel('Project',{exact:true})).toHaveValue(analyticsOtherProject);
  } finally { releaseFirst?.(); }
});


test('approved Custom access is not pre-denied by an advisory Free catalog', async ({page,context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:cookie('customfree'),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await page.goto('/dashboard/analytics');
  await expect(page.getByTestId('analytics-report')).toBeVisible();
  await expect(page.getByRole('table',{name:'Current latency distribution'})).toContainText('320 ms');
});

test('history ranges respect plan ceilings and commissioned retention', () => {
  expect(historyRanges('free', 90)).toEqual(['1h','24h','7d']);
  expect(historyRanges('flex')).toEqual(['1h','24h','7d','30d']);
  expect(historyRanges('team')).toEqual(['1h','24h','7d','30d','90d']);
  expect(historyRanges('custom', 45)).toEqual(['1h','24h','7d','30d','45d']);
  expect(historyRanges('custom', 360)).toContain('360d');
  expect(historyRanges('custom')).toEqual(['1h','24h','7d']);
});
