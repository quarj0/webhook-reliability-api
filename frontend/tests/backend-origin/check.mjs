import assert from "node:assert/strict";
import { backendControlURL } from "../../src/lib/backend-control-url.ts";
const origin = "https://api.hookstride.example";
const endpoint = "/control/v2/projects/12345678-1234-1234-1234-123456789012/events/";
for (const path of [endpoint, endpoint + "?page=1&search=some%20text", endpoint + "?query=https%3A%2F%2Fexample.invalid%2F"]) {
  assert.equal(backendControlURL(origin, path).href, origin + path);
}
for (const path of ["/control/v2/", "//example.invalid/control/v2/me/", "https://example.invalid/control/v2/me/", "/control/v2/../me/", "/control/v2/%2e%2e/me/", "/control/v2/%252e%252e/me/", "/control/v2/projects/%2fexample.invalid/", "/control/v2/\\example.invalid/", "/control/v2/me/#fragment", "/control/v2/me/?q=\nsecret", "/control/v2//me/"]) {
  assert.throws(() => backendControlURL(origin, path), /Unsupported backend endpoint/, path);
}
console.log("Backend origin: fixed authority, strict control paths, preserved encoded queries.");
