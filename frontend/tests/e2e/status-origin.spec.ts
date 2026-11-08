import { expect, test } from "@playwright/test";
import { publicStatusUrl } from "../../src/lib/status-origin";

test("development status checks the development backend, never production", () => {
  const devSite = "https://hookstride-dev.quarjoba.workers.dev";
  expect(publicStatusUrl(devSite, "https://api-dev.hookstride.com"))
    .toBe("https://api-dev.hookstride.com/status/");
  expect(publicStatusUrl(devSite, "https://api-dev.hookstride.voteeasy.net"))
    .toBe("https://api-dev.hookstride.voteeasy.net/status/");
  expect(publicStatusUrl(devSite, "https://api.hookstride.com")).toBeNull();
});

test("production keeps its own fixed status endpoint", () => {
  const prodSite = "https://hookstride.com";
  expect(publicStatusUrl(prodSite, "https://api.hookstride.com"))
    .toBe("https://api.hookstride.com/status/");
  expect(publicStatusUrl(prodSite, "https://api-dev.hookstride.com")).toBeNull();
});

test("status URL resolution rejects unknown and modified origins", () => {
  expect(publicStatusUrl(undefined, "https://api.hookstride.com")).toBeNull();
  expect(publicStatusUrl("https://hookstride-dev.quarjoba.workers.dev", undefined))
    .toBeNull();
  expect(publicStatusUrl("https://hookstride-dev.quarjoba.workers.dev",
    "https://api-dev.hookstride.com.attacker.example")).toBeNull();
  expect(publicStatusUrl("https://hookstride-dev.quarjoba.workers.dev",
    "http://api-dev.hookstride.com")).toBeNull();
  expect(publicStatusUrl("https://hookstride-dev.quarjoba.workers.dev",
    "https://api-dev.hookstride.com/evil")).toBeNull();
});
