export const STATUS_PAGE = "https://status.hookstride.com/";
export const FEED = STATUS_PAGE + "index.json";

const STATES = new Map([
  ["operational", ["Operational", 0x229954]],
  ["degraded", ["Degraded performance", 0xe0a217]],
  ["downtime", ["Service outage", 0xd13d3d]],
  ["maintenance", ["Maintenance", 0x4379ce]],
]);

const safeText = (value, length) =>
  typeof value === "string" ? value.replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, length) : "";

export function parseStatus(payload) {
  const page = payload?.data;
  const state = page?.attributes?.aggregate_state;
  if (page?.type !== "status_page" || page?.id !== "273265" || !STATES.has(state)) {
    return null;
  }

  const resources = new Map();
  const linked = page.relationships?.resources?.data;
  const eligible = new Set(Array.isArray(linked)
    ? linked.filter((x) => x?.type === "status_page_resource").map((x) => x.id)
    : []);
  for (const row of Array.isArray(payload.included) ? payload.included : []) {
    const name = safeText(row?.attributes?.public_name, 80);
    const status = row?.attributes?.status;
    if (row?.type === "status_page_resource" && eligible.has(row.id) &&
        name && STATES.has(status) && !row.attributes.status_not_updated_since) {
      resources.set(row.id, { id: row.id, name, status });
    }
  }
  return { state, resources: [...resources.values()] };
}

function componentChanges(before, after) {
  const byId = new Map(before.resources.map((r) => [r.id, r.status]));
  return after.resources.filter((r) => byId.has(r.id) && byId.get(r.id) !== r.status);
}

export function makeNotice(before, after) {
  const changed = componentChanges(before, after);
  const aggregateChanged = before.state !== after.state;
  if (!aggregateChanged && !changed.length) return null;

  const [current, color] = STATES.get(after.state);
  const restored = aggregateChanged && after.state === "operational";
  const title = restored ? "Hookstride: Service recovered" : aggregateChanged
    ? "Hookstride: " + current : "Hookstride: Component status changed";
  const label = (value) => STATES.get(value)[0];
  const context = (changed.length ? changed : after.resources.filter((r) => r.status !== "operational"))
    .slice(0, 8).map((r) => r.name + ": " + label(r.status)).join("\n");
  return {
    allowed_mentions: { parse: [] },
    embeds: [{
      title,
      url: STATUS_PAGE,
      color,
      description: aggregateChanged
        ? label(before.state) + " → " + current : "Overall status: " + current,
      ...(context ? { fields: [{ name: "Components", value: context }] } : {}),
      footer: { text: "Source: Hookstride’s public Better Stack status page" },
    }],
  };
}

const validWebhook = (url) => typeof url === "string" &&
  /^https:\/\/discord\.com\/api\/(?:v\d+\/)?webhooks\/\d+\/[A-Za-z0-9_-]+$/.test(url);

// Inject I/O for offline tests. The singleton Durable Object serializes this function.
export async function pollStatus({ scheduledTime, storage, webhook, fetcher = fetch }) {
  if (!validWebhook(webhook)) return "webhook_unconfigured";
  const previous = await storage.get("last-valid");
  if (!Number.isSafeInteger(scheduledTime) || scheduledTime <= (previous?.scheduledTime ?? 0)) {
    return "old_tick";
  }

  let next;
  try {
    const response = await fetcher(FEED, {
      headers: { accept: "application/vnd.api+json, application/json" },
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(10_000),
    });
    if (!response.ok) return "poll_failed";
    // The public JSON feed can be labeled text/html; validate the parsed schema.
    if (!response.body) return "poll_failed";
    // Bound parsing, including when no Content-Length is supplied.
    const reader = response.body.getReader();
    const chunks = [];
    let length = 0;
    while (true) {
      const item = await reader.read();
      if (item.done) break;
      length += item.value.length;
      if (length > 512 * 1024) {
        await reader.cancel();
        return "poll_failed";
      }
      chunks.push(item.value);
    }
    const bytes = new Uint8Array(length);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.length;
    }
    next = parseStatus(JSON.parse(new TextDecoder().decode(bytes)));
  } catch {
    return "poll_failed";
  }
  if (!next) return "poll_failed";

  const message = previous ? makeNotice(previous.snapshot, next) : null;
  // Persist the decision before posting. No automatic repeat after an ambiguous
  // Discord timeout. Future transitions still compare against Better Stack.
  await storage.put("last-valid", { scheduledTime, snapshot: next });
  if (!message) return previous ? "unchanged" : "baseline";

  try {
    const response = await fetcher(webhook + "?wait=true", {
      method: "POST",
      redirect: "error",
      signal: AbortSignal.timeout(10_000),
      headers: { "content-type": "application/json" },
      body: JSON.stringify(message),
    });
    return response.status === 200 ? "announced" : "discord_failed";
  } catch {
    return "discord_failed";
  }
}
