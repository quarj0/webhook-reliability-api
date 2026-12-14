const capabilities = [
  ["Sending and receiving", "Send signed app events through a project API. Verify incoming Stripe, Paystack, GitHub and custom HMAC webhooks."],
  ["Routing and fan-out", "Route incoming events by type or trusted reference. Flex and Team can match JSON fields on eligible sources. Supported projects can send to multiple destinations in one API call."],
  ["Payload transformations", "Choose a standard envelope, original JSON, or a JSON field map per supported destination. Field maps can rename fields and add fixed values without scripts."],
  ["Signing and idempotency", "Sign each delivery with a destination-specific HMAC key. Use an idempotency key when submitting events."],
  ["Retries and backoff", "Retry eligible delivery failures automatically with backoff and Retry-After support."],
  ["Replay and recovery", "Inspect failed deliveries and manually replay eligible retained events. Replays create new events."],
  ["Delivery logs and alerts", "See delivery attempts, status, queue metrics and exports. Configure delivery alerts where included in your plan."],
  ["Local development", "Use the CLI to send events, inspect deliveries and run a local listener."],
  ["Pricing model", "Free to start, with prepaid Flex credits and Team plans. No postpaid overages."],
] as const;

export const competitorComparisons = [
  {
    slug: "hookdeck",
    name: "Hookdeck Event Gateway",
    title: "Hookstride vs Hookdeck",
    description: "Compare Hookstride and Hookdeck Event Gateway on incoming routing, transformations, retries and webhook delivery.",
    intro: "Compare how Hookstride and Hookdeck Event Gateway route, transform and deliver webhooks. This comparison covers Event Gateway, not Hookdeck Outpost.",
    rows: [
      "HTTP sources accept events and route them to destinations through connections.",
      "Connections route events and can filter by headers, body or query parameters.",
      "JavaScript transformations run as connection rules.",
      "Sources verify requests; destinations can sign deliveries. Connection rules can deduplicate requests within a time window.",
      "Configure retry count, interval, strategy and eligible response codes.",
      "Retry an event or replay a request to one or more connections.",
      "Event and attempt history, metrics and issue notifications.",
      "The Hookdeck CLI can forward gateway events to localhost.",
      "Free Developer tier; paid plans combine a base fee with usage-based pricing.",
    ],
  },
  {
    slug: "svix",
    name: "Svix",
    title: "Hookstride vs Svix",
    description: "Compare Hookstride and Svix on outbound delivery, inbound webhooks, transformations, retries and pricing.",
    intro: "Compare Hookstride’s project-based delivery with Svix Dispatch for outbound webhooks and Svix Ingest for incoming traffic.",
    rows: [
      "Dispatch sends webhooks for applications. Ingest is a separate product for receiving and forwarding incoming webhooks.",
      "Dispatch endpoints can subscribe to selected event types.",
      "Dispatch supports JavaScript transformations per endpoint.",
      "Dispatch signs webhooks and accepts idempotency keys on send requests.",
      "Dispatch retries failed attempts with exponential backoff.",
      "Retry individual messages or use bulk recovery on supported endpoints.",
      "Inspect message attempts and operational events.",
      "Svix provides a CLI and Svix Play for testing webhook requests.",
      "Free Dispatch tier; paid plans can combine a base fee with usage-based pricing.",
    ],
  },
] as const;

export type CompetitorComparison = (typeof competitorComparisons)[number];

export function comparisonCapabilities(comparison: CompetitorComparison) {
  return capabilities.map(([capability, hookstride], index) => ({
    capability,
    hookstride,
    competitor: comparison.rows[index],
  }));
}
