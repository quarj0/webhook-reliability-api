import { createHash, createHmac } from "node:crypto";
import { strict as assert } from "node:assert";
import test from "node:test";
import { handlePortalRequest } from "./worker.mjs";

const host = "hooks.customer-example.com";
const origin = "https://" + host;
const env = { PORTAL_EDGE_HMAC_KEY: "a5".repeat(32), PORTAL_API_ORIGIN: "https://api.hookstride.com" };
const bearer = "Bearer whpor_" + "A".repeat(43);
const sha = (value) => createHash("sha256").update(value).digest("hex");

test("portal edge signs exact HTTPS hostname, path, bearer and body, strips unsafe headers", async () => {
  const target = "/control/v2/portal/events/?offset=5";
  const request = new Request(origin + target, {
    headers: {
      Authorization: bearer,
      Host: "evil.example.com",
      Cookie: "admin_session=forbidden",
      "X-Hookstride-Portal-Host": "fake.example.com",
      "X-Hookstride-Portal-Signature": "attacker",
    },
  });
  const response = await handlePortalRequest(request, env, async (url, init) => {
    const headers = init.headers;
    assert.equal(url, env.PORTAL_API_ORIGIN + target);
    assert.equal(init.redirect, "manual");
    assert.equal(headers.get("X-Hookstride-Portal-Host"), host);
    assert.equal(headers.get("Origin"), origin);
    assert.equal(headers.get("Cookie"), null);
    assert.equal(headers.get("Host"), null);
    const signed = JSON.stringify([
      "portal-edge-v1", host, "GET", target, headers.get("X-Hookstride-Portal-Time"),
      sha(bearer), sha(""),
    ]);
    const expected = createHmac("sha256", Buffer.from(env.PORTAL_EDGE_HMAC_KEY, "hex"))
      .update(signed).digest("hex");
    assert.equal(headers.get("X-Hookstride-Portal-Signature"), expected);
    return new Response("{}", { headers: { "Set-Cookie": "must-not-forward=1" } });
  });
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("Set-Cookie"), null);
  assert.equal(response.headers.get("Cache-Control"), "private, no-store");
});

test("no merchant, dashboard, login, arbitrary path, cross-origin, or control bearer proxy", async () => {
  const noForward = () => { throw new Error("unsafe route forwarded"); };
  for (const path of [
    "/", "/dashboard", "/signin", "/control/v2/projects/",
    "/control/v2/portal/events/../../projects/", "/control/v2/portal/events/?access_token=a",
  ]) {
    const reply = await handlePortalRequest(new Request(origin + path, {
      headers: { Authorization: bearer },
    }), env, noForward);
    assert.ok([400, 404].includes(reply.status));
  }
  const cross = await handlePortalRequest(new Request(origin + "/control/v2/portal/session/", {
    headers: { Authorization: bearer, Origin: "https://attacker.example.com" },
  }), env, noForward);
  assert.equal(cross.status, 403);
  const merchant = await handlePortalRequest(new Request(origin + "/control/v2/portal/session/", {
    headers: { Authorization: "Bearer control-token" },
  }), env, noForward);
  assert.equal(merchant.status, 401);
});

test("signed write uses exact bytes; rejects redirect and oversized body", async () => {
  const target = "/control/v2/portal/test/";
  const body = '{"request_id":"fixture"}';
  const request = new Request(origin + target, {
    method: "POST", body, headers: { Authorization: bearer, Origin: origin, "Content-Type": "application/json" },
  });
  const reply = await handlePortalRequest(request, env, async (url, init) => {
    assert.equal(url, env.PORTAL_API_ORIGIN + target);
    assert.equal(Buffer.from(init.body).toString(), body);
    const signed = JSON.stringify([
      "portal-edge-v1", host, "POST", target, init.headers.get("X-Hookstride-Portal-Time"),
      sha(bearer), sha(body),
    ]);
    assert.equal(init.headers.get("X-Hookstride-Portal-Signature"),
      createHmac("sha256", Buffer.from(env.PORTAL_EDGE_HMAC_KEY, "hex")).update(signed).digest("hex"));
    return new Response(null, { status: 302, headers: { Location: "https://attacker.example.com" } });
  });
  assert.equal(reply.status, 502);
  const big = new Request(origin + target, {
    method: "POST", body: "a".repeat(32769),
    headers: { Authorization: bearer, Origin: origin, "Content-Type": "application/json" },
  });
  assert.equal((await handlePortalRequest(big, env, () => { throw new Error(); })).status, 413);
});
