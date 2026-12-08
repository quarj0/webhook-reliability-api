# Plain JavaScript in a browser

The browser calls your own application, which authenticates the user, checks permission for the action, and sends an event with a server-side Hookstride SDK. Never expose a delivery key, Control API token or receiver signing secret to frontend code.

```js
import { requestDemoWebhook } from "./request-demo.mjs";

const result = await requestDemoWebhook({
  csrfToken: document.querySelector('meta[name="csrf-token"]')?.content,
});
console.log(result.eventId);
```

Implement `POST /api/demo-webhook` in your application before using the example. The endpoint must authenticate and authorize the user, verify the CSRF token when using a cookie session, rate limit the action, and build the event server-side. It should select a fixed or authorized destination, retain a server-generated idempotency key for the operation, and return HTTP 202 with `{ "event_id": "…" }` only after Hookstride accepts the request.

Use the SDK from Node.js for ordinary server-side JavaScript. The browser example is a same-origin application helper, not an authenticated Hookstride API client. Check Delivery Logs to confirm actual delivery.

Run the local test: `node --test sdk/examples/browser-js/request-demo.test.mjs`.
