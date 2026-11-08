import { expect, test } from "@playwright/test";
import { publicStatusUrlForHostname } from "../../src/lib/status-origin";

test("dev frontend always probes its own backend, not production", () => {
  expect(publicStatusUrlForHostname("hookstride-dev.quarjoba.workers.dev"))
    .toBe("https://api-dev.hookstride.com/status/");
});

test("production hosts continue to use the production API", () => {
  for (const hostname of ["hookstride.com", "www.hookstride.com"]) {
    expect(publicStatusUrlForHostname(hostname))
      .toBe("https://api.hookstride.com/status/");
  }
});

test("unrecognized request hosts cannot select an upstream", () => {
  for (const hostname of [
    "",
    "localhost",
    "preview.hookstride.com",
    "hookstride-dev.quarjoba.workers.dev.attacker.example",
    "api-dev.hookstride.com",
    "https://hookstride-dev.quarjoba.workers.dev",
    "HOOKSTRIDE-DEV.QUARJOBA.WORKERS.DEV",
  ]) {
    expect(publicStatusUrlForHostname(hostname)).toBeNull();
  }
});
