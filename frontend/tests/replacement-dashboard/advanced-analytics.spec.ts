import { historyRanges } from "../../src/lib/delivery-throughput";
import { createCipheriv, createHash, randomBytes } from 'node:crypto';
import { test, expect } from '@playwright/test';
import { parseAdvancedAnalytics, analyticsContractHeader, analyticsHistogramContract, type AnalyticsWindow } from '../../src/lib/advanced-analytics';
import { parseAnalyticsInventory } from '../../src/lib/analytics-projects';
import { analyticsSnapshot, analyticsProject, analyticsOtherProject, analyticsWorkspace, analyticsDestination } from './advanced-analytics-fixture.mjs';

function cookie(scenario = 'team') {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789';
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', createHash('sha256').update(secret).digest(), iv);
  const body = Buffer.concat([cipher.update(JSON.stringify({version: 1, token: `whrctl_fixture_analytics_${scenario}`, expiresAt: Date.now() + 30 * 60_000}), 'utf8'), cipher.final()]);
  return Buffer.concat([iv, cipher.getAuthTag(), body]).toString('base64url');
}
const headers = (scenario: string, histogram = true) => ({ Cookie: 'hookstride_web_session=' + cookie(scenario), ...(histogram?{[analyticsContractHeader]:analyticsHistogramContract}:{}) });
const url = (project = analyticsProject, window = '7d') => `/api/dashboard/live?section=advanced-analytics&project=${project}&window=${window}`;

test('validates exact measured receipts, retained ranges and no arbitrary payload fields', () => {
  for (const range of ['1h','24h','7d','30d'] as AnalyticsWindow[]) {
    const good = analyticsSnapshot(analyticsProject, range);
    expect(parseAdvancedAnalytics(good, analyticsProject, range)).toEqual(good);
  }
  const data = analyticsSnapshot();
  const stage=data.current.latency.end_to_end_ms;
  expect(stage.histogram).toBeDefined();
  const bins=stage.histogram!;
  expect(bins.reduce((sum,bin)=>sum+bin.count,0)).toBe(stage.samples);
  expect(bins.filter(bin=>bin.count>0)).toEqual([
    {lower_ms:50,upper_ms:100,count:1},{lower_ms:250,upper_ms:500,count:1},
  ]);
  const legacy=structuredClone(data);
  for(const metrics of [legacy.current,legacy.previous,...legacy.destinations,...legacy.sources].filter(Boolean))
    for(const row of Object.values(metrics!.latency))delete (row as Partial<typeof stage>).histogram;
  expect(parseAdvancedAnalytics(legacy,analyticsProject,'7d')).toEqual(legacy);
  const invalidBins=[
    bins.slice(0,-1),bins.map((bin,index)=>index===0?{...bin,lower_ms:1}:bin),
    bins.map((bin,index)=>index===0?{...bin,count:0.5}:bin),
    bins.map((bin,index)=>index===0?{...bin,count:1}:bin),
    bins.map((bin,index)=>index===0?{...bin,secret:'not allowed'}:bin),
    bins.map((bin,index)=>index===3?{...bin,count:0}:index===0?{...bin,count:1}:bin),
  ];
  for(const histogram of invalidBins)expect(parseAdvancedAnalytics({...data,current:{...data.current,latency:{
    ...data.current.latency,end_to_end_ms:{...stage,histogram}}}},analyticsProject,'7d')).toBeNull();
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

test('actual BFF negotiates legacy and histogram clients only after validating the same scoped receipt', async ({request}) => {
  const expected = analyticsSnapshot();
  const legacy = structuredClone(expected);
  for(const metrics of [legacy.current,legacy.previous,...legacy.destinations,...legacy.sources].filter(Boolean))
    for(const stage of Object.values(metrics!.latency))delete (stage as Partial<typeof stage>).histogram;
  // All four combinations: an old percentiles-only upstream or an additive
  // histogram upstream, with an already loaded legacy or current browser.
  for(const scenario of ['team','percentileonly'])for(const histogram of [false,true]){
    const response=await request.get(url(),{headers:headers(scenario,histogram)});
    expect(response.status()).toBe(200);
    expect(response.headers()['cache-control']).toContain('no-store');
    expect(response.headers()['vary'].toLowerCase()).toContain(analyticsContractHeader.toLowerCase());
    const wire=await response.json();
    expect(wire).toEqual(scenario==='team'&&histogram?expected:legacy);
    expect(parseAdvancedAnalytics(wire,analyticsProject,'7d')).toEqual(wire);
    if(!histogram)for(const metrics of [wire.current,wire.previous,...wire.destinations,...wire.sources].filter(Boolean))
      for(const stage of Object.values(metrics.latency))expect(Object.keys(stage as object).sort()).toEqual(['p50','p95','p99','samples']);
  }
  for(const invalidContract of ['future-v99', 'histogram-v1, histogram-v1','']){
    const response=await request.get(url(),{headers:{...headers('team',false),[analyticsContractHeader]:invalidContract}});
    expect(response.status()).toBe(400);expect((await response.json()).current).toBeUndefined();
  }
  for(const [scenario,status] of [['malformedhistogram',503],['wrongscope',503],['foreign',404],['denied',403]] as const)
    for(const histogram of [false,true]){
      const response=await request.get(url(),{headers:headers(scenario,histogram)});
      expect(response.status(),scenario).toBe(status);expect((await response.json()).current).toBeUndefined();
    }
});

for (const colorScheme of ['dark','light'] as const) for (const viewport of [{width:1366,height:768},{width:390,height:844},{width:320,height:740}]) {
  test(`actual analytics screen ${colorScheme} ${viewport.width}px renders measured data and scoped switches`, async ({page,context}) => {
    await context.addCookies([{name:'hookstride_web_session',value:cookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
    await page.setViewportSize(viewport); await page.emulateMedia({colorScheme});
    const errors: string[]=[]; page.on('pageerror',e=>errors.push(e.message));
    const requests: string[]=[], contracts: string[]=[]; page.on('request',r=>{ if(r.url().includes('/api/dashboard/live?section=advanced-analytics')) { requests.push(r.url()); contracts.push(r.headers()[analyticsContractHeader.toLowerCase()]); } });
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
    const histogram=report.getByRole('group',{name:'Current latency distribution histogram',exact:true});
    await expect(histogram).toBeVisible();
    await expect(histogram.getByRole('img',{name:'50–<100 ms: 1 sample',exact:true})).toBeVisible();
    await expect(histogram.getByRole('img',{name:'250–<500 ms: 1 sample',exact:true})).toBeVisible();
    await expect(histogram.getByRole('img',{name:'≥ 30,000 ms: 0 samples',exact:true})).toBeVisible();
    await expect(report.getByRole('table',{name:'Current latency distribution'})).toHaveCount(0);
    await report.getByLabel('Show exact Current latency distribution table').click();
    await expect(report.getByRole('table',{name:'Current latency distribution'})).toContainText('320 ms');
    const measurement=report.getByRole('group',{name:'Current latency distribution measurement',exact:true});
    await measurement.getByRole('button',{name:'Dispatch duration'}).click();
    await expect(histogram.getByRole('img',{name:'0–<10 ms: 2 samples',exact:true})).toBeVisible();
    await measurement.getByRole('button',{name:'End-to-end delivery'}).click();
    await expect(report.getByRole('group',{name:'Current HTTP status chart'})).toContainText('429');
    await expect(report.getByRole('group',{name:'Current failure breakdown chart'})).toContainText('HTTP server errors');
    await report.getByLabel('Show exact Current HTTP status codes table').click();
    await expect(report.getByRole('table',{name:'Current HTTP status codes'})).toContainText('429');
    await report.getByLabel('Show exact Current failure breakdown table').click();
    await expect(report.getByRole('table',{name:'Current failure breakdown'})).toContainText('HTTP server errors');
    const retryChart=report.getByTestId('retry-trend-chart');
    await expect(retryChart).toBeVisible();
    await retryChart.getByRole('button',{name:/3 first-attempt completions, 2 retry completions/}).focus();
    await expect(retryChart.getByRole('status')).toContainText('5 total attempts · 3 first-attempt · 2 retries');
    const legend = report.getByRole('group',{name:'Retry trend legend'});
    await expect(legend).toBeVisible();
    await expect(legend).toContainText('Exact counts are in the table.');
    await expect(legend).not.toContainText(/Indigo|Amber/i);
    const lines=retryChart.locator('path[data-series]');
    await expect(lines).toHaveCount(2);
    const swatchColors: string[]=[];
    for (const [index,label] of ['First-attempt completions','Retry completions'].entries()) {
      const swatch=legend.getByText(label,{exact:true}).locator('..').locator('[aria-hidden="true"]');
      const fill=await swatch.evaluate(node=>getComputedStyle(node).backgroundColor);
      const stroke=await lines.nth(index).evaluate(node=>getComputedStyle(node).stroke);
      expect(fill).toBe(stroke);swatchColors.push(fill);
    }
    expect(swatchColors[0]).not.toBe(swatchColors[1]);
    await expect(lines.nth(1)).toHaveAttribute('stroke-dasharray','5 4');
    const first=legend.getByRole('button',{name:'First-attempt completions',exact:true});
    const retry=legend.getByRole('button',{name:'Retry completions',exact:true});
    const fullFirst=await retryChart.locator('path[data-series=first]').getAttribute('d');
    const fullRetry=await retryChart.locator('path[data-series=retry]').getAttribute('d');
    await expect(first).toHaveAttribute('aria-pressed','true');
    await expect(retry).toHaveAttribute('aria-pressed','true');
    await retry.click();
    await expect(first).toHaveAttribute('aria-pressed','false');
    await expect(retryChart.locator('path[data-series=first]')).toHaveCount(0);
    await expect(retryChart.locator('path[data-series=retry]')).toHaveAttribute('d',fullRetry!);
    await expect(retryChart.getByText('Showing only retry completions. The original shared scale stays fixed.')).toBeVisible();
    await retryChart.getByRole('slider',{name:'Inspect UTC interval'}).focus();
    await retryChart.getByRole('slider',{name:'Inspect UTC interval'}).press('End');
    await expect(retryChart.getByRole('status')).toContainText('0 total attempts · 0 first-attempt · 0 retries');
    await retryChart.getByRole('slider',{name:'Inspect UTC interval'}).press('Home');
    await expect(retryChart.getByRole('status')).toContainText('5 total attempts · 3 first-attempt · 2 retries');
    await first.focus();
    await first.press('Enter');
    await expect(retryChart.locator('path[data-series=retry]')).toHaveCount(0);
    await expect(retryChart.locator('path[data-series=first]')).toHaveAttribute('d',fullFirst!);
    await first.press('Space');
    await expect(lines).toHaveCount(2);
    await retry.click();
    await expect(lines).toHaveCount(1);
    await legend.getByRole('button',{name:'Show all'}).click();
    await expect(lines).toHaveCount(2);

    await report.getByLabel('Show exact Retry trend by UTC interval table').click();
    await expect(report.getByRole('table',{name:'Retry trend by UTC interval'})).toContainText('2');
    await expect(report.getByRole('group',{name:'Destination performance chart'})).toContainText(analyticsDestination);
    await report.getByLabel('Compare destinations by').selectOption('p95');
    await expect(report.getByRole('group',{name:'Destination performance chart'})).toContainText('320 ms');
    await report.getByLabel('Show exact Destination performance table').click();
    await expect(report.getByRole('table',{name:'Destination performance'})).toContainText(analyticsDestination);
    await report.getByRole('button',{name:`Inspect destination ${analyticsDestination}`}).click();
    await expect(report.getByRole('group',{name:'Destination latency distribution histogram'})).toBeVisible();
    await report.getByLabel('Show exact Destination latency distribution table').click();
    await expect(report.getByRole('table',{name:'Destination latency distribution'})).toBeVisible();
    await expect(report.getByRole('group',{name:'Source performance chart'})).toBeVisible();
    await report.getByLabel('Show exact Source performance table').click();
    await expect(report.getByRole('table',{name:'Source performance'})).toBeVisible();
    await expect(report.getByRole('group',{name:'Current and previous period charts'})).toBeVisible();
    const comparison=report.getByRole('group',{name:'Accepted HTTP events comparison'});
    const periodLegend=report.getByRole('group',{name:'Period comparison legend'});
    const currentWidth=await comparison.locator('li').filter({hasText:'Current'}).locator('[style]').getAttribute('style');
    await periodLegend.getByRole('button',{name:'Current',exact:true}).click();
    await expect(comparison.locator('li')).toHaveCount(1);
    await expect(comparison.locator('li').locator('[style]')).toHaveAttribute('style',currentWidth!);
    await periodLegend.getByRole('button',{name:'Current',exact:true}).dblclick();
    await expect(comparison.locator('li')).toHaveCount(1);
    await expect(comparison.locator('li')).toContainText('Previous');
    await periodLegend.getByRole('button',{name:'Previous',exact:true}).dblclick();
    await expect(comparison.locator('li')).toContainText('Current');
    await expect(comparison.locator('li').locator('[style]')).toHaveAttribute('style',currentWidth!);
    await expect(lines).toHaveCount(2); // independent charts
    await retry.click();
    const analyticsResponse=page.waitForResponse(response=>response.url().includes('/api/dashboard/live?section=advanced-analytics')&&response.status()===200);
    await page.getByRole('button',{name:'Refresh analytics',exact:true}).click();
    await analyticsResponse;
    await expect(retryChart.locator('path[data-series=retry]')).toHaveAttribute('d',fullRetry!);
    await expect(first).toHaveAttribute('aria-pressed','false');
    await expect(comparison.locator('li')).toHaveCount(1);
    await periodLegend.getByRole('button',{name:'Show all'}).click();
    await expect(comparison.locator('li')).toHaveCount(2);

    const prior=report.getByRole('group',{name:'Previous latency distribution histogram'});
    await expect(prior.getByRole('img',{name:'10–<25 ms: 1 sample',exact:true})).toBeVisible();
    await expect(prior.getByRole('img',{name:'50–<100 ms: 1 sample',exact:true})).toBeVisible();
    await page.getByRole('button',{name:'30d',exact:true}).click();
    await expect(page.getByText('The previous full time range is outside the retained history. Comparison is unavailable.')).toBeVisible();
    await expect(report.getByRole('group',{name:'Current and previous period charts'})).toHaveCount(0);
    await expect(report.getByRole('group',{name:'Previous latency distribution histogram'})).toHaveCount(0);
    await expect(retryChart.locator('path[data-series]')).toHaveCount(2); // new range resets isolation
    const styles=await page.locator('.hs-dashboard').evaluate(root=>({background:getComputedStyle(root).backgroundColor,foreground:getComputedStyle(root).color,overflow:document.documentElement.scrollWidth-document.documentElement.clientWidth,regions:[...root.querySelectorAll('[role=region]')].map(r=>({scroll:r.scrollWidth,width:r.clientWidth,overflow:getComputedStyle(r).overflowX}))}));
    expect(styles.background).toBe(colorScheme==='light'?'rgb(247, 247, 249)':'rgb(9, 9, 11)');
    expect(styles.foreground).not.toBe(styles.background); expect(styles.overflow).toBeLessThanOrEqual(1);
    expect(styles.regions.every(r=>r.scroll<=r.width+1||['auto','scroll'].includes(r.overflow))).toBeTruthy();
    await page.getByLabel('Project',{exact:true}).selectOption(analyticsOtherProject);
    await expect(page.getByText('No recorded HTTP status codes.')).toBeVisible();
    await expect(report.getByRole('group',{name:'Current latency distribution histogram'})).toHaveCount(0);
    await expect(report.getByText('No measured latency samples for end-to-end delivery in this period.').first()).toBeVisible();
    await report.getByLabel('Show exact Current latency distribution table').click();
    await expect(report.getByRole('table',{name:'Current latency distribution'})).not.toContainText('320 ms');
    await expect(report.getByRole('table',{name:'Current latency distribution'})).toContainText('—');
    expect(requests.some(r=>r.includes(`project=${analyticsOtherProject}`))).toBeTruthy();
    expect(contracts).toEqual(requests.map(()=>analyticsHistogramContract));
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
    await expect(page.getByRole('group',{name:'Current latency distribution histogram'})).toHaveCount(0);
    await page.getByLabel('Show exact Current latency distribution table').click();
    await expect(page.getByRole('table',{name:'Current latency distribution'})).not.toContainText('320 ms');
    await expect(page.getByLabel('Project',{exact:true})).toHaveValue(analyticsOtherProject);
  } finally { releaseFirst?.(); }
});


test('approved Custom access is not pre-denied by an advisory Free catalog', async ({page,context}) => {
  await context.addCookies([{name:'hookstride_web_session',value:cookie('customfree'),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await page.goto('/dashboard/analytics');
  await expect(page.getByTestId('analytics-report')).toBeVisible();
  await expect(page.getByRole('group',{name:'Current latency distribution histogram'})).toBeVisible();
  await page.getByLabel('Show exact Current latency distribution table').click();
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

test('older percentile-only receipts never fabricate latency bins; resource charts sort actual units',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:cookie('percentileonly'),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await page.goto('/dashboard/analytics');
  const report=page.getByTestId('analytics-report');
  await expect(report.getByRole('group',{name:'Current latency distribution percentile profile'})).toBeVisible();
  await expect(report.getByRole('group',{name:'Current latency distribution histogram'})).toHaveCount(0);
  await expect(report.getByText('Measured percentile profile. This response does not include histogram bins.').first()).toBeVisible();
  await expect(report.getByRole('group',{name:'Previous latency distribution percentile profile'})).toBeVisible();
  await context.addCookies([{name:'hookstride_web_session',value:cookie('multi'),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await page.reload();
  const destinations=report.getByRole('group',{name:'Destination performance chart'});
  const groups=destinations.locator('li');
  await expect(groups).toHaveCount(2);
  await expect(groups.first()).toContainText(analyticsDestination);
  await expect(groups.first()).toContainText('3 accepted');
  await report.getByLabel('Compare destinations by').selectOption('success');
  await expect(groups.first()).toContainText('50.00%');
  await expect(groups.last()).toContainText('100.00%');
  await report.getByLabel('Compare destinations by').selectOption('p95');
  await expect(groups.first()).toContainText('320 ms');
  await expect(groups.last()).toContainText('50 ms');
  await expect(report.getByRole('group',{name:'Source performance chart'}).locator('li')).toHaveCount(2);
});

test('touch legend controls isolate and restore, and a new project starts with both series',async({browser})=>{
  const context=await browser.newContext({baseURL:'http://127.0.0.1:3213',viewport:{width:390,height:844},hasTouch:true,isMobile:true});
  try {
    await context.addCookies([{name:'hookstride_web_session',value:cookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
    const page=await context.newPage();
    await page.goto('/dashboard/analytics');
    const chart=page.getByTestId('retry-trend-chart');
    const legend=chart.getByRole('group',{name:'Retry trend legend'});
    const first=legend.getByRole('button',{name:'First-attempt completions',exact:true});
    const retry=legend.getByRole('button',{name:'Retry completions',exact:true});
    await first.tap();
    await expect(chart.locator('path[data-series=retry]')).toHaveCount(0);
    await retry.tap();
    await expect(chart.locator('path[data-series=first]')).toHaveCount(0);
    await retry.tap();
    await expect(chart.locator('path[data-series]')).toHaveCount(2);
    await first.tap();
    await legend.getByRole('button',{name:'Show all'}).tap();
    await expect(chart.locator('path[data-series]')).toHaveCount(2);
    await retry.tap();
    await page.getByLabel('Project',{exact:true}).selectOption(analyticsOtherProject);
    await expect(page.getByText('No recorded HTTP status codes.')).toBeVisible();
    await expect(first).toHaveAttribute('aria-pressed','true');
    await expect(retry).toHaveAttribute('aria-pressed','true');
    await expect(chart.locator('path[data-series]')).toHaveCount(2);
  } finally { await context.close(); }
});
