import assert from "node:assert/strict";
import { test } from "node:test";
import { requestDemoWebhook } from "./request-demo.mjs";

test("calls only the app's same-origin fixed action without Hookstride credentials", async (t) => {
  t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(url, "/api/demo-webhook");
    assert.equal(init.method, "POST");
    assert.equal(init.credentials, "same-origin");
    assert.equal(init.redirect, "error");
    assert.deepEqual(init.headers, {
      "Content-Type": "application/json",
      "X-CSRF-Token": "application-only-token",
    });
    return Response.json({ event_id: "demo-event" }, { status: 202 });
  });
  assert.deepEqual(
    await requestDemoWebhook({ csrfToken: "application-only-token" }),
    { eventId: "demo-event" },
  );
});

test("does not make a request without the application token or expose rejected response text", async (t) => {
  const mock = t.mock.method(globalThis, "fetch", async () =>
    new Response("private server details", { status: 403 }),
  );
  await assert.rejects(requestDemoWebhook(), TypeError);
  assert.equal(mock.mock.callCount(), 0);
  await assert.rejects(
    requestDemoWebhook({ csrfToken: "application-only-token" }),
    /Your application did not accept/,
  );
  assert.equal(mock.mock.callCount(), 1);
});
