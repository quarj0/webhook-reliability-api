const capabilities = [
  [
    "Sending and receiving",
    "Send signed app events through a project API. Verify supported incoming signatures and route events.",
  ],
  [
    "Routing and fan-out",
    "Route incoming events by type, trusted reference, or JSON fields on supported plans. Fan out outbound events to multiple destinations in one call.",
  ],
  [
    "Payload transformations",
    "Choose a standard envelope, original JSON, or a declarative JSON field map per destination without running custom scripts.",
  ],
  [
    "Signing and idempotency",
    "Sign each delivery with a destination-specific HMAC-SHA256 key. Submit events with Idempotency-Key deduplication.",
  ],
  [
    "Retries and backoff",
    "Automatic retries for eligible failures with exponential backoff and Retry-After header support.",
  ],
  [
    "Replay and polling",
    "Manual replay of eligible retained events. Check workspace availability for other recovery options.",
  ],
  [
    "Delivery logs and alerts",
    "Delivery attempts, status history, queue metrics, exports, and delivery health alerts.",
  ],
  [
    "Local development",
    "CLI to send events, manage projects and inspect deliveries.",
  ],
  [
    "Pricing model",
    "See Pricing for current workspace allowances and offers.",
  ],
] as const;

export const unifiedComparisonMatrix = [
  {
    capability: "Inbound & outbound",
    hookstride: "Inbound sources and signed outbound delivery",
    svix: "Separate Dispatch & Ingest products",
    hookdeck: "Event Gateway (Outpost for outbound)",
    hook0: "Outbound-focused event delivery",
  },
  {
    capability: "Native source verification",
    hookstride: "Provider-specific verification and custom HMAC",
    svix: "Ingest source verification",
    hookdeck: "Source verification rules",
    hook0: "Client signature verification documented, hosted intake unverified",
  },
  {
    capability: "Routing & filtering",
    hookstride: "Event type, reference & JSON-field matching",
    svix: "Event type subscriptions",
    hookdeck: "Headers, body & query filters",
    hook0: "Event types and label filters",
  },
  {
    capability: "Recovery & replay",
    hookstride: "Eligible retries and manual replay. Bulk replay requires Flex or Team.",
    svix: "Exponential backoff & bulk recovery",
    hookdeck: "Configurable retries & request replay",
    hook0: "Automatic retries & manual replay",
  },
  {
    capability: "Pull / polling streams",
    hookstride: "Check workspace availability",
    svix: "Review polling endpoint support separately",
    hookdeck: "Push connections",
    hook0: "Push delivery",
  },
  {
    capability: "Transformations",
    hookstride: "Envelope, raw JSON, or field mapping",
    svix: "JavaScript per endpoint",
    hookdeck: "JavaScript connection rules",
    hook0: "Template / payload format",
  },
  {
    capability: "Pricing model",
    hookstride: "See Pricing for current offers",
    svix: "Tiered monthly base + metered usage",
    hookdeck: "Tiered monthly base + usage",
    hook0: "Open-source / hosted plans",
  },
] as const;

export const competitorComparisons = [
  {
    slug: "hookdeck",
    name: "Hookdeck Event Gateway",
    title: "Hookstride vs Hookdeck",
    description:
      "Compare Hookstride and Hookdeck Event Gateway on incoming routing, transformations, retries and webhook delivery.",
    intro:
      "Compare how Hookstride and Hookdeck Event Gateway route, transform and deliver webhooks. This comparison covers Event Gateway, not Hookdeck Outpost.",
    rows: [
      "HTTP sources accept events and route them to destinations through connections.",
      "Connections route events and can filter by headers, body or query parameters.",
      "JavaScript transformations run as connection rules.",
      "Sources verify requests; destinations can sign deliveries. Connection rules can deduplicate requests within a time window.",
      "Configure retry count, interval, strategy and eligible response codes.",
      "Retry an event or replay a request to one or more connections.",
      "Event and attempt history, metrics and issue notifications.",
      "The Hookdeck CLI can forward gateway events to localhost.",
      "Paid plans combine a base fee with usage-based pricing.",
    ],
  },
  {
    slug: "svix",
    name: "Svix",
    title: "Hookstride vs Svix",
    description:
      "Compare Hookstride and Svix on outbound delivery, inbound webhooks, transformations, retries and pricing.",
    intro:
      "Compare Hookstride’s project-based delivery with Svix Dispatch for outbound webhooks and Svix Ingest for incoming traffic.",
    rows: [
      "Dispatch sends webhooks for applications. Ingest is a separate product for receiving and forwarding incoming webhooks.",
      "Dispatch endpoints can subscribe to selected event types.",
      "Dispatch supports JavaScript transformations per endpoint.",
      "Dispatch signs webhooks and accepts idempotency keys on send requests.",
      "Dispatch retries failed attempts with exponential backoff.",
      "Retry individual messages or use bulk recovery on supported endpoints.",
      "Inspect message attempts and operational events.",
      "Svix provides a CLI and Svix Play for testing webhook requests.",
      "Paid plans combine a base fee with usage-based pricing.",
    ],
  },
  {
    slug: "hook0",
    name: "Hook0",
    title: "Hookstride vs Hook0",
    description:
      "Compare Hookstride and Hook0 on outbound delivery, incoming source verification, routing, and replay.",
    intro:
      "Compare Hookstride’s bidirectional webhook platform with Hook0’s self-hosted and managed outbound webhook service.",
    rows: [
      "Focused primarily on outbound application webhooks.",
      "Subscriptions filter outbound events by event type and labels.",
      "Structured payload formatting for outbound events.",
      "Signed outbound deliveries with webhook secrets.",
      "Automatic retries for failed outbound deliveries.",
      "Manual replay of retained events.",
      "Delivery attempt logs and event inspection.",
      "CLI and API tooling for sending and testing events.",
      "Self-hosted under SSPL-1.0 or managed cloud with paid overages.",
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
