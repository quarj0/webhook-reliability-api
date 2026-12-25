import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const root = new URL('../../', import.meta.url);
const read = path => readFileSync(new URL(path, root), 'utf8');
const catalog = JSON.parse(read('src/data/api-catalog.json'));
assert.equal(catalog.version, 'v2');
assert.deepEqual(catalog.groups.map(group => group.id), ['webhook', 'ingress', 'control']);
const operations = new Map();
for (const row of catalog.endpoints) {
  const key = `${row.method} ${row.path}`;
  assert(!operations.has(key), `Duplicate documentation operation: ${key}`);
  operations.set(key, row);
  assert.match(row.path, /^\/(?:api|control)\/v2\//);
  if (row.path.startsWith('/control/v2/')) {
    const registration = row.path === '/control/v2/incoming/register-reference/' && row.method === 'POST';
    const publicEndpoint = row.path === '/control/v2/billing/catalog/' || (row.path.startsWith('/control/v2/auth/') && row.method === 'POST' && !row.path.endsWith('/logout/'));
    assert.equal(row.auth, registration ? 'registration' : publicEndpoint ? 'none' : 'control', key);
  } else {
    assert.equal(row.auth, ['/api/v2/health/', '/api/v2/sources/catalog/'].includes(row.path) ? 'none' : 'project', key);
  }
}
const prefix = '/control/v2/projects/{project_id}/';
const verify = (method, path) => assert(operations.has(`${method} ${prefix}${path}`), `${method} ${path} missing`);
for (const method of ['GET', 'POST']) {
  verify(method, 'destinations/');
  verify(method, 'destinations/{destination_id}/delivery/');
  verify(method, 'incoming/sources/');
  verify(method, 'incoming/route-lifecycle/');
  verify(method, 'incoming/bindings/');
  verify(method, 'incoming/registration-keys/');
}
verify('GET', 'destinations/{destination_id}/');
verify('PATCH', 'destinations/{destination_id}/');
verify('POST', 'destinations/{destination_id}/rotate-secret/');
verify('PATCH', 'incoming/sources/{source_id}/');
verify('POST', 'incoming/sources/{source_id}/secret/');
for (const method of ['GET', 'PATCH', 'DELETE']) verify(method, 'incoming/sources/{source_id}/lifecycle/');
for (const method of ['PATCH', 'DELETE']) {
  verify(method, 'incoming/route-lifecycle/{route_id}/');
  assert(operations.get(`${method} ${prefix}incoming/route-lifecycle/{route_id}/`).body.expected_revision);
}
verify('POST', 'incoming/registration-keys/{key_id}/revoke/');
verify('DELETE', 'incoming/bindings/{binding_id}/');
verify('POST', 'incoming/registration-keys/{key_id}/rotate/');
const registration = operations.get('POST /control/v2/incoming/register-reference/');
assert.equal(registration.auth, 'registration');
assert.deepEqual(registration.body, { reference: 'ORDER-123' });
assert.equal(registration.status, 201);
assert.equal(catalog.endpoints.length, 66);
assert(!catalog.endpoints.some(row => /no (canonical |public )?v2 .*?(callback|deletion|delete route)|public v2 reference-registration callback is not available/i.test(row.description)));
assert(operations.has('POST /api/v2/events/'));
assert(operations.has('GET /api/v2/health/'));
const references = ['src/app/docs/page.tsx', 'src/app/docs/performance/page.tsx', 'src/app/how-it-works/page.tsx', 'src/app/integrations/page.tsx', 'src/components/docs-shell.tsx', 'src/components/docs-reference-content.tsx'];
const anchor = row => `endpoint-${row.method.toLowerCase()}-${row.path.replace(/[^a-z0-9]+/gi, '-').replace(/^-|-$/g, '').toLowerCase()}`;
const anchors = new Set(catalog.endpoints.map(anchor));
for (const file of references) {
  const text = read(file);
  assert(!/\/(?:api|control|ingest)\/v1\//.test(text), `Legacy Hookstride route in ${file}`);
  assert(!/#endpoint-(?:get|post|put|patch|delete)-(?:api|control|ingest)-v1/.test(text), `Stale legacy anchor in ${file}`);
  for (const match of text.matchAll(/#(endpoint-[a-z0-9-]+)"/g)) {
    assert(anchors.has(match[1]), `Broken documentation endpoint anchor ${match[1]} in ${file}`);
  }
}
// The upstream authority is tested independently by Django's mounted-route
// resolver and public Go registration regression on backend-dev. This frontend
// check keeps the published docs and snippet credential labels aligned.
console.log(`v2 documented operation contract passed (${catalog.endpoints.length} operations)`);
