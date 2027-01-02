import { test, expect } from '@playwright/test';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';
import {
  validateDestinationObservations, destinationObservationDisplay,
  formatSuccessLatency, formatQueueDepth,
} from '../../src/lib/destination-observability';

const projectId = '11111111-1111-1111-1111-111111111111';
const workspaceId = '22222222-2222-2222-2222-222222222222';
const destinationId = '33333333-3333-3333-3333-333333333333';
const otherId = '44444444-4444-4444-4444-444444444444';
const sample = {
  destination: destinationId, total: 12, delivered: 9, failed: 1,
  terminal_success_rate: 90, mean_receiver_response_ms: 123.45,
  queued_count: 2, queued_count_capped: false, oldest_queued_age_seconds: 75,
  circuit_state: 'closed', dispatch_concurrency: 4,
};
const envelope = {
  project: projectId, observed_at: '2026-12-18T05:00:00Z',
  recovery_available: true, results: [sample],
};

test('validates destination observations against the requested project and inventory page', () => {
  const good = validateDestinationObservations(envelope, projectId, [destinationId, otherId]);
  expect(good?.size).toBe(1);
  expect(good?.get(otherId)).toBeUndefined();
  expect(destinationObservationDisplay(good?.get(destinationId), destinationId)).toMatchObject({
    successRate: 90, avgLatency: 123.45, concurrency: '4 permits',
    circuitState: 'Closed', queueDepth: 2, oldestPending: '1m 15s', events24h: 12,
  });
  expect(destinationObservationDisplay(good?.get(destinationId), otherId).successRate).toBe('—');
  for (const malformed of [
    {...envelope, project: otherId},
    {...envelope, observed_at: 'not-a-time'},
    {...envelope, observed_at: '2026-12-18T05:00:00'},
    {...envelope, results: [sample, sample]},
    {...envelope, results: [{...sample, destination: otherId}]},
    {...envelope, results: [{...sample, delivered: 13}]},
    {...envelope, results: [{...sample, terminal_success_rate: 100}]},
    {...envelope, results: [{...sample, mean_receiver_response_ms: -1}]},
    {...envelope, results: [{...sample, queued_count_capped: true}]},
    {...envelope, results: [{...sample, circuit_state: 'invented-state'}]},
    {...envelope, results: [{...sample, dispatch_concurrency: 200}]},
    {...envelope, recovery_available: false},
  ]) expect(validateDestinationObservations(malformed, projectId, [destinationId])).toBeNull();
  expect(validateDestinationObservations(envelope, projectId, [destinationId, destinationId])).toBeNull();
  expect(validateDestinationObservations(envelope, projectId, [])).toBeNull();
  const capped = validateDestinationObservations({...envelope, results: [{
    ...sample, queued_count: 10000, queued_count_capped: true, oldest_queued_age_seconds: null,
  }]}, projectId, [destinationId]);
  const display = destinationObservationDisplay(capped?.get(destinationId), destinationId);
  expect(formatQueueDepth(display.queueDepth)).toBe('10,000+ queued');
  expect(display.oldestPending).toBe('—');

  const unavailable = validateDestinationObservations({...envelope, recovery_available: false, results: [{
    ...sample, total: 0, delivered: 0, failed: 0, terminal_success_rate: null,
    mean_receiver_response_ms: null, queued_count: null,
    oldest_queued_age_seconds: null, circuit_state: null, dispatch_concurrency: null,
  }]}, projectId, [destinationId]);
  const absent = destinationObservationDisplay(unavailable?.get(destinationId), destinationId);
  expect(absent.events24h).toBe(0);
  expect(formatSuccessLatency(absent.successRate, absent.avgLatency)).toBe('— • —');
  expect(formatQueueDepth(absent.queueDepth)).toBe('—');
});

function fixtureCookie() {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789';
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', createHash('sha256').update(secret).digest(), iv);
  const payload = JSON.stringify({version:1,token:'whrctl_fixture_not_a_real_token',expiresAt:Date.now()+60_000*30});
  const encrypted = Buffer.concat([cipher.update(payload, 'utf8'), cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString('base64url');
}

test('existing live cards distinguish measured destination telemetry from unavailable values', async ({ page, context }) => {
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await page.route('**/api/dashboard/account?*', route => route.fulfill({status:503,json:{detail:'Unavailable'}}));
  await page.route('**/api/dashboard/live**', async route => {
    const query = new URL(route.request().url()).searchParams;
    if (query.get('section') === 'billing') return route.fulfill({json:{allowance:{effective_plan:'team',events_remaining:37}}});
    if (query.get('section') === 'destination-health') {
      expect(query.get('project')).toBe(projectId);
      expect(query.get('destination')).toBe(destinationId);
      return route.fulfill({json:{status:'Active', circuit:'Closed', queued:'2', failures:0,
        concurrency:4, cooldownSeconds:12, times:{Observed:envelope.observed_at}}});
    }
    if (query.get('section') === 'destinations') return route.fulfill({json:{
      results:[
        {id:destinationId,name:'Measured receiver',url:'https://measured.example.invalid',is_active:true,transport:'http',
          observation:{...sample,observed_at:envelope.observed_at,recovery_available:true}},
        {id:otherId,name:'Unobserved receiver',url:'https://unobserved.example.invalid',is_active:true,transport:'http',
          observation:null},
      ],count:2,page:1,hasNext:false,hasPrevious:false,capabilities:{edit:true,dispatchRate:true},
    }});
    if (query.get('section') === 'sources') return route.fulfill({json:{sources:[],routes:[],capabilities:{}}});
    if (query.get('section') === 'logs') return route.fulfill({json:{results:[],count:0}});
    if (query.has('section')) return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{
      user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},
      capabilities:{create:true,deletion:true},
      memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],
      projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Live project',slug:'live-project',environment:'production',role:'owner',is_active:true}],
    }});
  });
  await page.goto('/dashboard?mode=production&section=overview');
  await expect(page.getByRole('row').filter({hasText:'Measured receiver'})).toContainText('90% • 123.45ms');
  await expect(page.getByRole('row').filter({hasText:'Unobserved receiver'})).toContainText('— • —');
  await page.locator('nav').getByRole('button',{name:/^Destinations/}).click();
  await expect(page.getByText('90% • 123.45ms',{exact:true})).toBeVisible();
  await expect(page.getByText('4 permits',{exact:true})).toBeVisible();
  await expect(page.getByText(/req\/s/)).toHaveCount(0);
  let rate: number | null = null;
  await page.route('**/api/control/projects/'+projectId+'/destinations/'+destinationId+'/rate-limit', route => {
    if (route.request().method() === 'POST') rate = route.request().postDataJSON().requests_per_second;
    return route.fulfill({json:{project:projectId,destination:destinationId,requests_per_second:rate,
      revision:envelope.observed_at,pending:true}});
  });
  await page.getByText('Destination rate limit',{exact:true}).first().click();
  const field = page.getByLabel(/Requests per second/);
  await field.fill('201');
  await expect(page.getByRole('button',{name:'Save limit'})).toBeDisabled();
  await field.fill('17');
  await page.getByRole('button',{name:'Save limit'}).click();
  await expect(page.getByText('17 requests/s · Awaiting sync')).toBeVisible();
  await page.getByRole('button',{name:'Remove limit'}).click();
  await expect(page.getByText('No additional cap · Awaiting sync')).toBeVisible();
  await page.getByText('Recovery health',{exact:true}).first().click();
  await expect(page.getByText('12 s remaining',{exact:true})).toBeVisible();
  await expect(page.getByText('2 queued • 1m 15s',{exact:true})).toBeVisible();
  await expect(page.getByText('—% • —ms',{exact:true})).toHaveCount(0);
  await expect(page.getByText('— queued • —',{exact:true})).toHaveCount(0);
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Measured receiver',exact:true})).toHaveCount(0);
  await expect(page.getByText('90% • 123.45ms',{exact:true})).toHaveCount(0);
});
