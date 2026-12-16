import { test, expect } from '@playwright/test';

test('live adapter rejects unauthenticated inventory and project reads', async ({ request }) => {
  for (const path of ['/api/dashboard/live', '/api/dashboard/live?section=overview&project=11111111-1111-1111-1111-111111111111']) {
    const response = await request.get(path);
    expect(response.status()).toBe(401);
    expect(response.headers()['cache-control']).toContain('no-store');
  }
});
