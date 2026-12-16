import { test, expect } from '@playwright/test';

test('live dashboard requires an authenticated session', async ({ page }) => {
  await page.goto('/dashboard/live');
  await expect(page).toHaveURL(/\/login(?:\?|$)/);
  await expect(page.locator('[data-dashboard-preview]')).toHaveCount(0);
});
