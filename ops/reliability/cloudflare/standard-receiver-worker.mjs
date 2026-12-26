// Separate isolated Standard Webhooks QA worker; never selected by the legacy
// receiver manifest. Reuse receipt storage, not its signing verification.
export { SyntheticReceiver } from "./receiver-worker.mjs";
import { authorized, boundedBody } from "./receiver-verification.mjs";
import { verifyStandardDelivery } from "./standard-receiver-verification.mjs";

function json(value, status = 200) {
  return Response.json(value, { status, headers: { "Cache-Control": "no-store" } });
}

export default {
  async fetch(request, env) {
    if (!env.STANDARD_SIGNING_SECRET || !env.RECEIPT_TOKEN) {
      return json({ error: "receiver_not_configured" }, 503);
    }
    const url = new URL(request.url);
    const stub = env.RECEIVER.get(env.RECEIVER.idFromName("isolated-standard-synthetic-receiver-v1"));
    if (url.pathname === "/summary" && request.method === "GET") {
      if (!await authorized(request.headers.get("Authorization"), env.RECEIPT_TOKEN)) return json({ error: "unauthorized" }, 401);
      return stub.fetch("https://receiver.internal/summary");
    }
    const receipt = /^\/receipts\/([0-9a-f]{32})$/.exec(url.pathname);
    if (receipt && request.method === "GET") {
      if (!await authorized(request.headers.get("Authorization"), env.RECEIPT_TOKEN)) return json({ error: "unauthorized" }, 401);
      return stub.fetch("https://receiver.internal/" + receipt[1]);
    }
    if (url.pathname !== "/hookstride" || request.method !== "POST") return json({ error: "not_found" }, 404);
    if ((request.headers.get("Content-Type") || "").split(";", 1)[0].trim().toLowerCase() !== "application/json") return json({ error: "json_required" }, 415);
    const bytes = await boundedBody(request);
    if (bytes === null) return json({ error: "invalid_size" }, 413);
    const verified = await verifyStandardDelivery(env.STANDARD_SIGNING_SECRET, request.headers, bytes);
    if (!verified) return json({ error: "invalid_signature_or_probe" }, 401);
    return stub.fetch("https://receiver.internal/record", { method: "POST", body: JSON.stringify(verified) });
  },
};
