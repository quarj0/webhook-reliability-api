import { test, expect } from '@playwright/test';
import { accountProfile, accountProfileDisplay, publicAccountSummary } from '../../src/lib/account-profile';

const identity = '70ab5928-40d4-4d30-8f20-9f75851fc912';
const base = { id: 12, email: 'fixture@example.invalid', first_name: 'Fixture', last_name: 'User' };

test('account profile preserves only verified backend metadata and is backward compatible', () => {
  expect(accountProfile({ ...base, date_joined: '2026-08-14T12:15:00.123456Z', authentication_method: 'google', token: 'private' })).toEqual({
    ...base, id: null, public_id: null, date_joined: '2026-08-14T12:15:00.123Z', authentication_method: 'google',
  });
  expect(accountProfileDisplay(accountProfile(base))).toEqual({ authProvider: 'Unknown', createdAt: '—' });
  expect(accountProfileDisplay(accountProfile({ ...base, date_joined: 'invalid', authentication_method: 'linked_google' }))).toEqual({ authProvider: 'Unknown', createdAt: '—' });
  expect(accountProfileDisplay(accountProfile({ ...base, date_joined: '2026-08-14T12:15:00Z', authentication_method: 'email_code' }))).toEqual({ authProvider: 'Email code', createdAt: '2026-08-14' });
  expect(accountProfileDisplay(accountProfile({ ...base, date_joined: '2026-08-14T12:15:00Z', authentication_method: 'password' })).authProvider).toBe('Password');
  expect(accountProfileDisplay(accountProfile({ ...base, authentication_method: 'saml' })).authProvider).toBe('SAML SSO');
  expect(accountProfile(null)).toBeNull();
});


test('only a backend-provided random public account identity is displayed', () => {
  const profile = accountProfile({ ...base, public_id: identity });
  expect(profile?.id).toBe(identity);
  expect(profile?.public_id).toBe(identity);
  expect(accountProfile({ ...base, public_id: '2' })?.id).toBeNull();
  expect(accountProfile({ ...base, id: '12' })?.id).toBeNull();
  expect(publicAccountSummary({ ...base, public_id: identity, token: 'secret' })).toEqual({
    id: identity, public_id: identity, email: base.email, first_name: base.first_name,
    last_name: base.last_name,
  });
  expect(publicAccountSummary(base)?.id).toBeNull();
});


test("inventory summary includes only verified account profile metadata",()=>{
  const id="70ab5928-40d4-4d30-8f20-9f75851fc912";
  const summary=publicAccountSummary({id:12,public_id:id,email:"fixture@example.invalid",date_joined:"2026-11-01T10:00:00Z",authentication_method:"google",private:"do-not-copy"});
  expect(summary).toEqual({id,public_id:id,email:"fixture@example.invalid",first_name:"",last_name:"",date_joined:"2026-11-01T10:00:00.000Z",authentication_method:"google"});
  expect(publicAccountSummary({id:12,email:"fixture@example.invalid",date_joined:"not-a-date",authentication_method:"made-up"})).toMatchObject({id:null,public_id:null,date_joined:null,authentication_method:null});
});


test("dashboard date display distinguishes calendar, zoned instants and malformed/unknown values", async()=>{
  const {formatDashboardDate}=await import("../../src/components/dashboard-date");
  expect(formatDashboardDate("2026-12-21")).toBe("21 Dec 2026");
  expect(formatDashboardDate("2026-12-21T23:30:00-05:00")).toBe("22 Dec 2026, 04:30:00 UTC");
  expect(formatDashboardDate("2026-12-21T12:00:00.123456Z")).toBe("21 Dec 2026, 12:00:00 UTC");
  for (const v of [null,undefined,"","invalid","2026-02-30","2026-12-21T25:00:00Z","2026-12-21T12:00:00"]) expect(formatDashboardDate(v)).toBe("—");
  expect(formatDashboardDate("09:12:10")).toBe("09:12:10");
});
