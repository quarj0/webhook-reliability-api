// Test-only synthetic contract matching the additive Control API. No actual
// credentials or customer events; all upstream traffic stays isolated TLS.
export const analyticsProject = '11111111-1111-4111-8111-111111111111';
export const analyticsOtherProject = '44444444-4444-4444-8444-444444444444';
export const analyticsWorkspace = '22222222-2222-4222-8222-222222222222';
export const analyticsDestination = '33333333-3333-4333-8333-333333333333';
export const analyticsSource = '55555555-5555-4555-8555-555555555555';
const user = { id: 12, public_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', email: 'fixture@example.invalid', first_name: 'Fixture', last_name: 'User' };
const windows = { '1h': [600, 6], '24h': [14400, 6], '7d': [86400, 7], '30d': [432000, 6], '90d': [1296000, 6] };
const ms = value => new Date(value).toISOString();
const boundaries=[0,10,25,50,100,250,500,1000,5000,30000,null];
// Exact synthetic measured samples, not extrapolated percentile bins.
function latency(samples){
  const ordered=[...samples].sort((a,b)=>a-b);
  const percentile=p=>ordered.length?ordered[Math.ceil(ordered.length*p/100)-1]:null;
  return {samples:ordered.length,p50:percentile(50),p95:percentile(95),p99:percentile(99),
    histogram:boundaries.slice(0,-1).map((lower_ms,index)=>({lower_ms,upper_ms:boundaries[index+1],
      count:ordered.filter(value=>value>=lower_ms&&(boundaries[index+1]===null||value<boundaries[index+1])).length}))};
}
const emptyLatency = () => latency([]);
function periodMetrics(empty = false) {
  if (empty) return { events: { accepted: 0, delivered: 0, failed: 0, pending: 0, recovered_after_retry: 0 },
    attempts: { total: 0, retried: 0, with_http_status: 0 }, latency: { end_to_end_ms: emptyLatency(), dispatch_ms: emptyLatency(), receiver_ms: emptyLatency() }, http_status: [], failures: [] };
  return { events: { accepted: 4, delivered: 2, failed: 1, pending: 1, recovered_after_retry: 1 },
    attempts: { total: 5, retried: 2, with_http_status: 4 }, latency: {
      end_to_end_ms: latency([50,320]),
      dispatch_ms: latency([1,2,10,20,25]), receiver_ms: latency([5,30,60,91]) },
    http_status: [{ status: 200, count: 2 }, { status: 429, count: 1 }, { status: 503, count: 1 }],
    failures: [{ kind: 'http_4xx', count: 1 }, { kind: 'http_5xx', count: 1 }, { kind: 'transport_or_unknown', count: 1 }] };
}
function previousMetrics(empty){
  if(empty)return periodMetrics(true);
  return {events:{accepted:2,delivered:2,failed:0,pending:0,recovered_after_retry:0},
    attempts:{total:2,retried:0,with_http_status:2},latency:{
      end_to_end_ms:latency([20,80]),dispatch_ms:latency([1,5]),receiver_ms:latency([9,25])},
    http_status:[{status:200,count:2}],failures:[]};
}
function resourceGroups(){
  return [{events:{accepted:3,delivered:1,failed:1,pending:1,recovered_after_retry:0},
      attempts:{total:3,retried:1,with_http_status:2},latency:{end_to_end_ms:latency([320]),dispatch_ms:latency([1,10,25]),receiver_ms:latency([5,91])},
      http_status:[{status:200,count:1},{status:503,count:1}],failures:[{kind:'http_5xx',count:1},{kind:'transport_or_unknown',count:1}]},
    {events:{accepted:1,delivered:1,failed:0,pending:0,recovered_after_retry:1},attempts:{total:2,retried:1,with_http_status:2},
      latency:{end_to_end_ms:latency([50]),dispatch_ms:latency([2,20]),receiver_ms:latency([30,60])},
      http_status:[{status:200,count:1},{status:429,count:1}],failures:[{kind:'http_4xx',count:1}]}];
}
export function analyticsSnapshot(project = analyticsProject, window = '7d', empty = false, retention = 90) {
  const [seconds, buckets] = windows[window], step = seconds * 1000, duration = step * buckets;
  const end = Date.parse('2026-12-26T12:00:00Z'), requested = end - duration, start = Math.max(requested, end - retention * 86400000);
  const previous = duration * 2 <= retention * 86400000;
  const current = periodMetrics(empty), destination = { id: analyticsDestination, ...periodMetrics(empty) };
  const source = { id: analyticsSource, ...periodMetrics(empty) };
  return { project, environment: 'production', window, captured_at: ms(end), current: { ...current, start: ms(start), end: ms(end) },
    previous: previous ? { ...previousMetrics(empty), start: ms(requested - duration), end: ms(requested) } : null,
    destinations: empty ? [] : [destination], sources: empty ? [] : [source],
    retry_trend: Array.from({ length: Math.ceil((end-start)/step) }, (_, index) => ({ start: ms(start + index * step), attempts: !empty && index === 0 ? 5 : 0, retries: !empty && index === 0 ? 2 : 0 })),
    coverage: { retention_days: retention, current_complete_by_retention: start === requested, previous_complete_by_retention: previous,
      requested_start: ms(requested), source_unattributed_events: 0, destination_groups: empty ? 0 : 1, source_groups: empty ? 0 : 1, resource_limit: 100 } };
}
const send = (response, status, value, headers={}) => { response.writeHead(status, headers); response.end(JSON.stringify(value)); };
export function analyticsFixture(request, response) {
  const match = /^Bearer whrctl_fixture_analytics_(team|free|flex|custom|customfree|denied|legacy|foreign|testing|malformed|malformedhistogram|wrongscope|unavailable|bounded|viewer|contributor|norole|empty|oversized|streamoversized|percentileonly|multi)$/.exec(request.headers.authorization ?? '');
  if (!match) return false;
  const scenario = match[1], url = new URL(request.url, 'https://fixture.invalid');
  const plan = scenario === 'customfree' ? 'free' : ['free','flex','custom'].includes(scenario) ? scenario : 'team';
  if (request.method === 'GET' && url.pathname === '/control/v2/me/') { send(response, 200, { user, memberships: [{ account_id: analyticsWorkspace, account_name: 'Verified workspace', role: 'owner' }] }); return true; }
  if (request.method === 'GET' && request.url === '/control/v2/projects/?environment=production') {
    const projects = [analyticsProject, analyticsOtherProject].map((id, i) => ({ id, account_id: analyticsWorkspace, account_name: 'Verified workspace', name: i === 0 ? 'Measured project' : 'Second project', slug: `project-${i}`, environment: scenario === 'testing' ? 'testing' : 'production', role: scenario === 'norole' ? 'unknown' : scenario === 'viewer' ? 'viewer' : scenario === 'contributor' ? 'contributor' : 'owner', is_active: true,
      workspace_plan_features: { version: 1, plan, included: { advanced_analytics: plan === 'team' || plan === 'custom' } } }));
    send(response, 200, scenario === 'foreign' ? [] : projects,
      scenario === 'legacy' ? {} : {'X-Hookstride-Project-Environment':'v1:production'}); return true;
  }
  if (request.method === 'OPTIONS') { send(response, 200, {}, { Allow: 'GET, POST, DELETE' }); return true; }
  const analytics = /^\/control\/v2\/projects\/([0-9a-f-]+)\/advanced-analytics\/$/.exec(url.pathname);
  if (request.method === 'GET' && analytics) {
    if (['free', 'flex', 'denied'].includes(scenario)) { send(response, 403, { code: 'PLAN_FEATURE_REQUIRED', detail: 'not entitled' }); return true; }
    if (scenario === 'unavailable') { send(response, 503, { detail: 'unavailable' }); return true; }
    if (scenario === 'oversized') { response.writeHead(200, {'Content-Length': String(5 * 1024 * 1024)}); response.end('x'.repeat(5 * 1024 * 1024)); return true; }
    if (scenario === 'streamoversized') { response.writeHead(200); for(let i=0;i<5;i++) response.write('x'.repeat(1024 * 1024)); response.end(); return true; }
    if (scenario === 'bounded') { send(response, 503, { code: 'ANALYTICS_WINDOW_TOO_LARGE', detail: 'choose smaller' }); return true; }
    const project = analytics[1], range = url.searchParams.get('window');
    if (!Object.hasOwn(windows, range)) { send(response, 400, { detail: 'bad range' }); return true; }
    const data = analyticsSnapshot(project, range, scenario === 'empty' || project === analyticsOtherProject, range === '30d' ? 30 : 90);
    if(scenario==='percentileonly')for(const metrics of [data.current,data.previous,...data.destinations,...data.sources].filter(Boolean))
      for(const stage of Object.values(metrics.latency))delete stage.histogram;
    if(scenario==='multi'&&project===analyticsProject){
      const groups=resourceGroups();
      data.destinations=[{id:analyticsDestination,...groups[0]},{id:'66666666-6666-4666-8666-666666666666',...groups[1]}];
      data.sources=[{id:analyticsSource,...groups[0]},{id:'77777777-7777-4777-8777-777777777777',...groups[1]}];
      data.coverage.destination_groups=2;data.coverage.source_groups=2;
    }
    if (scenario === 'malformed') data.current.latency.end_to_end_ms.p99 = -1;
    if (scenario === 'malformedhistogram') data.current.latency.end_to_end_ms.histogram[0].count = 1;
    if (scenario === 'wrongscope') data.project = analyticsOtherProject;
    send(response, 200, data); return true;
  }
  send(response, 404, { detail: 'Unexpected fixture path' }); return true;
}
