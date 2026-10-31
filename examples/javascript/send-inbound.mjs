// Node.js 20+. Never put the signing secret into a browser/client bundle.
// WEBHOOK_SOURCE_URL=https://.../ingest/v1/SOURCE_UUID/
// WEBHOOK_SOURCE_SECRET=your-one-time-secret
import { createHmac, randomUUID } from "node:crypto";

const url = process.env.WEBHOOK_SOURCE_URL;
const secret = process.env.WEBHOOK_SOURCE_SECRET;
if (!url || !secret) throw new Error("Set WEBHOOK_SOURCE_URL and WEBHOOK_SOURCE_SECRET");

const timestamp = String(Math.floor(Date.now() / 1000));
const body = JSON.stringify({
  id: randomUUID(),
  type: "order.created",
  data: { order_id: "ord_123", status: "created" },
});
const signature = createHmac("sha256", secret)
  .update(timestamp + "." + body, "utf8")
  .digest("hex");

const response = await fetch(url, {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    "X-Webhook-Timestamp": timestamp,
    "X-Webhook-Signature": "sha256=" + signature,
  },
  body,
});
if (!response.ok) throw new Error(`Gateway returned HTTP ${response.status}`);
console.log(await response.json());
