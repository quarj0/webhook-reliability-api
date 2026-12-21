import { test, expect } from '@playwright/test';
import { accountProfile, accountProfileDisplay } from '../../src/lib/account-profile';

const base = { id: 12, email: 'fixture@example.invalid', first_name: 'Fixture', last_name: 'User' };

test('account profile preserves only verified backend metadata and is backward compatible', () => {
  expect(accountProfile({ ...base, date_joined: '2026-08-14T12:15:00.123456Z', authentication_method: 'google', token: 'private' })).toEqual({
    ...base, date_joined: '2026-08-14T12:15:00.123Z', authentication_method: 'google',
  });
  expect(accountProfileDisplay(accountProfile(base))).toEqual({ authProvider: 'Unknown', createdAt: '—' });
  expect(accountProfileDisplay(accountProfile({ ...base, date_joined: 'invalid', authentication_method: 'linked_google' }))).toEqual({ authProvider: 'Unknown', createdAt: '—' });
  expect(accountProfileDisplay(accountProfile({ ...base, date_joined: '2026-08-14T12:15:00Z', authentication_method: 'email_code' }))).toEqual({ authProvider: 'Email code', createdAt: '2026-08-14' });
  expect(accountProfileDisplay(accountProfile({ ...base, date_joined: '2026-08-14T12:15:00Z', authentication_method: 'password' })).authProvider).toBe('Password');
  expect(accountProfileDisplay(accountProfile({ ...base, authentication_method: 'saml' })).authProvider).toBe('SAML SSO');
  expect(accountProfile(null)).toBeNull();
});
