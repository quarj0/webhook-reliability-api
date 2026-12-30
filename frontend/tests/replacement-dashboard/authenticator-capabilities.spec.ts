import { expect, test } from "@playwright/test";
import { accountAuthenticatorCapabilities } from "../../src/lib/account-authenticator-capabilities";

const base = "/control/v2/security/authenticator/";

test("authenticator capabilities fail closed without an authenticated grant", async () => {
  const probes: string[] = [];
  const probe = async (path: string) => { probes.push(path); return true; };
  for (const enabled of [false, true]) {
    expect(await accountAuthenticatorCapabilities({ enabled }, probe)).toEqual({
      enabled, can_enable: false, can_disable: false, can_rotate: false,
    });
  }
  expect(probes).toEqual([]);
});

test("a granted authenticator action still requires its exact supported operation", async () => {
  const probes: string[] = [];
  const probe = async (path: string) => { probes.push(path); return path.endsWith("/rotate/"); };
  expect(await accountAuthenticatorCapabilities({ enabled: false, can_enable: true }, probe)).toEqual({
    enabled: false, can_enable: false, can_disable: false, can_rotate: false,
  });
  expect(await accountAuthenticatorCapabilities(
    { enabled: true, can_disable: true, can_rotate: true }, probe,
  )).toEqual({ enabled: true, can_enable: false, can_disable: false, can_rotate: true });
  expect(probes).toEqual([base + "start/", base + "disable/", base + "recovery-codes/rotate/"]);
});
