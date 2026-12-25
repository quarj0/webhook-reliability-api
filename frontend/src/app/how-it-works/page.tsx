import type { Metadata } from "next";
import Link from "next/link";
import { publicMetadata } from "@/lib/public-metadata";
import { PublicShell } from "@/components/public-shell";
import { DeliveryFlowDiagram } from "@/components/delivery-flow-diagram";

export const metadata: Metadata = publicMetadata(
  "How Hookstride works — Bidirectional webhook delivery & replay",
  "Architecture guide to Hookstride outbound webhook delivery, inbound provider verification, HMAC-SHA256 signing, retries, DLQ replay, credential isolation, and prepaid allowances.",
  "/how-it-works",
);

const SECTIONS = [
  { id: "what", num: "01", label: "Architecture" },
  { id: "why", num: "02", label: "Failure resilience" },
  { id: "use-cases", num: "03", label: "Production workloads" },
  { id: "flow", num: "04", label: "Event lifecycle" },
  { id: "realtime", num: "05", label: "Service isolation" },
  { id: "responsibilities", num: "06", label: "Shared responsibility" },
  { id: "credentials", num: "07", label: "Credential boundaries" },
  { id: "setup", num: "08", label: "First delivery" },
  { id: "questions", num: "09", label: "Technical FAQ" },
] as const;

const PILLARS = [
  {
    tag: "OUTBOUND",
    title: "Per-destination signing",
    copy: "Standard envelope, raw JSON, or mapped fields signed independently with durable retries.",
  },
  {
    tag: "INBOUND",
    title: "Verified fan-out",
    copy: "Authenticate supported provider webhooks, including Shopify where enabled, and custom HMAC senders before routing.",
  },
  {
    tag: "RECOVERY",
    title: "DLQ & replayable history",
    copy: "Inspect failed attempts and replay terminal events without re-triggering upstream writes.",
  },
] as const;

const USE_CASES = [
  {
    eyebrow: "COMMUNICATION WORKFLOWS",
    title: "Chat & notification triggers",
    endpoint: "message.created",
    body: "After your messaging service commits a record, dispatch message.created to an isolated notification worker. Hookstride does not send SMS, email, or push directly.",
  },
  {
    eyebrow: "BOOKINGS & LOGISTICS",
    title: "Reservation state transitions",
    endpoint: "booking.confirmed",
    body: "Fan out booking.confirmed to scheduling, inventory, and operations consumers with independent delivery receipts and eligible retries.",
  },
  {
    eyebrow: "SAAS & COLLABORATION",
    title: "Audit trails & automation",
    endpoint: "task.updated",
    body: "Publish task.updated to downstream audit pipelines, CRM syncs, or background workers without coupling your core write path.",
  },
  {
    eyebrow: "COMMERCE, IDENTITY & IOT",
    title: "Settlement, KYC & telemetry",
    endpoint: "order.paid · device.alert",
    body: "Route custom application events through one authenticated API. Hookstride does not infer payments, messages, or device state automatically.",
  },
] as const;

const FLOW_STEPS = [
  {
    step: "01",
    title: "Commit state in your source system",
    detail:
      "Your backend durably persists the mutation (for example, task T-104) before emitting an integration event.",
  },
  {
    step: "02",
    title: "Submit an idempotent event",
    detail:
      "Use the canonical v2 reference for POST /api/v2/events/ (verify the deployed API version before migrating), with your Hookstride project API key, target destination UUID, event type, and a stable Idempotency-Key.",
  },
  {
    step: "03",
    title: "Persist, check quota, and enqueue",
    detail:
      "Hookstride validates authorization, enforces workspace allowance rules, records the event, and schedules outbound delivery.",
  },
  {
    step: "04",
    title: "Deliver signed HTTPS JSON",
    detail:
      "Hookstride formats the payload (standard envelope, raw JSON, or field map), signs it for that destination, and POSTs to the registered HTTPS URL.",
  },
  {
    step: "05",
    title: "Verify, deduplicate, and acknowledge",
    detail:
      "Your receiver validates the signature and timestamp, checks event deduplication, records work safely, and returns HTTP 2xx.",
  },
  {
    step: "06",
    title: "Audit attempts & replay on demand",
    detail:
      "Transient 5xx/network failures back off automatically; operators can inspect attempt logs or replay terminal events from the API or dashboard.",
  },
] as const;

const RESPONSIBILITY_ROWS = [
  {
    task: "Decide when a booking, message, or workflow event occurred",
    app: "Yes",
    hookstride: "No",
  },
  {
    task: "Submit the event using a project API key",
    app: "Yes",
    hookstride: "Accept & persist",
  },
  {
    task: "Provide an HTTPS receiving endpoint",
    app: "Yes (or existing receiver)",
    hookstride: "Store destination URL",
  },
  {
    task: "Sign, queue, and retry webhook delivery",
    app: "No",
    hookstride: "Yes",
  },
  {
    task: "Verify signatures and deduplicate at the receiver",
    app: "Yes",
    hookstride: "Provide signed headers",
  },
  {
    task: "Execute application-specific business logic",
    app: "Yes",
    hookstride: "No",
  },
  {
    task: "Track delivery attempts and trigger manual replay",
    app: "Dashboard / API",
    hookstride: "Yes",
  },
] as const;

const CREDENTIAL_ROWS = [
  {
    credential: "Stripe publishable key (pk_...)",
    placement: "Checkout frontend only when using Stripe client-side SDKs.",
  },
  {
    credential: "Stripe secret API key (sk_...)",
    placement:
      "Your backend environment or KMS/secret manager — never Hookstride's outgoing API.",
  },
  {
    credential: "Stripe webhook signing secret (whsec_...)",
    placement:
      "Hookstride Connections → Incoming sources → Stripe → Signing secret (or your own receiver if self-verified).",
  },
  {
    credential: "Paystack public key (pk_...)",
    placement: "Your application checkout frontend.",
  },
  {
    credential: "Paystack secret key (sk_...)",
    placement:
      "Keep on your backend. Prefer a dedicated endpoint signing secret for timestamped verification; legacy signatures may require a full-access key — assess risk before sharing with any relay.",
  },
  {
    credential: "Hookstride project API key",
    placement:
      "Sending backend environment; provision in Dashboard → API keys.",
  },
  {
    credential: "Hookstride destination signing secret",
    placement:
      "Receiving backend environment; issued once when creating a destination.",
  },
] as const;

const FAQ_ITEMS = [
  {
    q: "What does each plan include?",
    a: "Free, 30-day prepaid Team, and prepaid Flex have different workspace allowances and retention. Team and Flex support extra projects and invitations; unused active Flex credits carry forward. See Pricing for list prices and the signed-in workspace checkout for confirmed current offers in GHS.",
  },
  {
    q: "What can Hookstride do?",
    a: "Hookstride handles bidirectional webhook delivery: signed outbound events with retries, searchable logs, idempotency, and replay, plus inbound verification and routing for Stripe, Paystack, GitHub, Shopify (where enabled in Connections), and compatible Custom HMAC senders.",
  },
  {
    q: "Can Hookstride deliver notification events from a chat app?",
    a: "Yes. After your chat server persists a message, it can emit message.created to Hookstride so a separate notification service sends email, SMS, or push.",
  },
  {
    q: "Do I need to build an entire webhook system?",
    a: "No. You own event emission and receiver verification/processing; Hookstride provides queueing, signing, backoff retries, attempt logs, and replay. Receivers must handle delivery at least once, not exactly once, within retry and retention limits.",
  },
  {
    q: "Can I put my website's homepage as the destination?",
    a: "No. Destinations must accept POST requests, validate signatures, persist/process events safely, and return HTTP 2xx.",
  },
  {
    q: "Do recipients need a Hookstride account?",
    a: "No. Only the sending project needs Hookstride credentials; receivers only need the signature verification contract and destination secret.",
  },
  {
    q: "Can I start without creating a receiver?",
    a: "Yes. Point a staging test at a temporary webhook inspector, then switch to your production HTTPS endpoint before handling real customer data.",
  },
  {
    q: "Can I send one event to multiple destinations?",
    a: "Yes. The canonical v2 reference describes POST /api/v2/events/ for one destination; POST /api/v2/events/fanout/ with an Idempotency-Key dispatches independently signed, retried deliveries per destination (1 allowance unit per destination). Inbound routes can also fan out to multiple destinations.",
  },
  {
    q: "Should I paste my Stripe or Paystack secret API key into Hookstride?",
    a: "Prefer dedicated webhook signing secrets. Keep full-access provider keys on your backend; some legacy Paystack compatibility modes need a full-access key, so assess the risk before enabling those modes. Never paste secrets into support tickets.",
  },
  {
    q: "Does Hookstride receive external provider webhooks too?",
    a: "Yes. Configure an incoming source, provider signing secret, and route to an active destination — or verify upstream in your own service and publish to Hookstride.",
  },
] as const;

export default function HowPage() {
  const faqJsonLd = {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    mainEntity: FAQ_ITEMS.map((item) => ({
      "@type": "Question",
      name: item.q,
      acceptedAnswer: { "@type": "Answer", text: item.a },
    })),
  };

  const articleJsonLd = {
    "@context": "https://schema.org",
    "@type": "TechArticle",
    headline: "How Hookstride works",
    description:
      "Enterprise architecture guide for outbound signed webhook delivery, inbound provider verification, retries, DLQ replay, and credential isolation.",
    url: "https://hookstride.com/how-it-works",
    author: { "@type": "Organization", name: "Hookstride" },
    publisher: { "@type": "Organization", name: "Hookstride" },
  };

  const breadcrumbJsonLd = {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: [
      { "@type": "ListItem", position: 1, name: "Home", item: "https://hookstride.com/" },
      {
        "@type": "ListItem",
        position: 2,
        name: "How it works",
        item: "https://hookstride.com/how-it-works",
      },
    ],
  };

  return (
    <PublicShell>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(articleJsonLd) }}
      />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(faqJsonLd) }}
      />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(breadcrumbJsonLd) }}
      />

      <main id="main" className="public-lifecycle min-h-screen text-zinc-100">
        {/* Hero + Live Flow */}
        <section className="border-b border-zinc-800/80 bg-[#0c0c0f] py-14 sm:py-18">
          <div className="mx-auto max-w-6xl space-y-10 px-6">
            <div className="grid grid-cols-1 gap-8 lg:grid-cols-12 lg:items-end">
              <div className="space-y-5 lg:col-span-8">
                <div className="inline-flex items-center gap-2 rounded-full border border-orange-500/30 bg-orange-500/10 px-3 py-1 font-mono text-[11px] uppercase tracking-wider text-orange-300">
                  Bidirectional Webhook System
                </div>
                <h1 className="text-4xl font-bold tracking-tight text-zinc-50 sm:text-5xl">
                  How Hookstride works
                </h1>
                <p className="max-w-2xl text-base leading-relaxed text-zinc-400">
                  Emit signed outbound events, verify and fan out inbound
                  provider webhooks, absorb 503/429 outages with backoff, and
                  replay dead-lettered deliveries while keeping business logic in
                  your services.
                </p>
                <div className="flex flex-wrap items-center gap-3 pt-1">
                  <Link
                    href="/docs#quickstart"
                    className="inline-flex items-center gap-2 rounded-lg bg-orange-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition-colors hover:bg-orange-400"
                  >
                    Start the technical guide <span aria-hidden="true">→</span>
                  </Link>
                  <Link
                    href="/tools"
                    className="inline-flex items-center gap-2 rounded-lg border border-zinc-800 bg-[#111114] px-4 py-2.5 text-sm font-medium text-zinc-200 transition-colors hover:border-zinc-700"
                  >
                    HMAC &amp; backoff tools
                  </Link>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3 lg:col-span-4">
                <div className="rounded-xl border border-zinc-800 bg-[#111114] p-4">
                  <div className="font-mono text-[10px] uppercase tracking-wider text-orange-400">
                    Guarantee
                  </div>
                  <div className="mt-1 text-sm font-semibold text-zinc-100">
                    At-least-once
                  </div>
                  <p className="mt-1 text-xs text-zinc-400">
                    Idempotent intake &amp; replayable history.
                  </p>
                </div>
                <div className="rounded-xl border border-zinc-800 bg-[#111114] p-4">
                  <div className="font-mono text-[10px] uppercase tracking-wider text-orange-400">
                    Billing
                  </div>
                  <div className="mt-1 text-sm font-semibold text-zinc-100">
                    Prepaid credits
                  </div>
                  <p className="mt-1 text-xs text-zinc-400">
                    No surprise postpaid overages.
                  </p>
                </div>
              </div>
            </div>

            <DeliveryFlowDiagram />

            <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
              {PILLARS.map((p) => (
                <div
                  key={p.tag}
                  className="rounded-xl border border-zinc-800/90 bg-[#111114] p-4"
                >
                  <div className="font-mono text-[10px] uppercase tracking-wider text-orange-400">
                    {p.tag}
                  </div>
                  <div className="mt-1 text-sm font-semibold text-zinc-100">
                    {p.title}
                  </div>
                  <p className="mt-1 text-xs leading-relaxed text-zinc-400">
                    {p.copy}
                  </p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* Body + Sticky TOC */}
        <div className="mx-auto grid max-w-6xl grid-cols-1 gap-10 px-6 py-14 lg:grid-cols-[220px_minmax(0,1fr)]">
          <aside className="hidden lg:block">
            <nav
              aria-label="How Hookstride works sections"
              className="sticky top-24 rounded-2xl border border-zinc-800 bg-[#111114] p-3"
            >
              <div className="px-2.5 pb-2 font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                On this page
              </div>
              <ul className="space-y-0.5 text-xs">
                {SECTIONS.map((s) => (
                  <li key={s.id}>
                    <a
                      href={`#${s.id}`}
                      className="flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-zinc-400 transition-colors hover:bg-zinc-900 hover:text-zinc-100"
                    >
                      <span className="font-mono text-[10px] text-orange-400">
                        {s.num}
                      </span>
                      <span>{s.label}</span>
                    </a>
                  </li>
                ))}
              </ul>
            </nav>
          </aside>

          <div className="space-y-16">
            <section id="what" className="scroll-mt-24 space-y-4">
              <div className="font-mono text-xs uppercase tracking-wider text-orange-400">
                01 / Architecture
              </div>
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-50 sm:text-3xl">
                Webhooks connect services. Hookstride makes delivery auditable.
              </h2>
              <p className="text-sm leading-relaxed text-zinc-300 sm:text-base">
                Hookstride accepts authenticated events, persists them, signs
                outbound HTTPS deliveries per destination, and tracks every
                attempt. On the inbound side, it verifies supported provider
                webhooks and routes matching events using filters, trusted
                references, and bounded fan-out.{" "}
                <Link
                  href="/integrations"
                  className="text-orange-400 underline underline-offset-4 hover:text-orange-300"
                >
                  Explore integrations &amp; routing →
                </Link>
              </p>
              <p className="text-sm leading-relaxed text-zinc-400">
                Destinations can receive the standard envelope, original JSON, or
                a mapped field shape.{" "}
                <Link
                  href="/guides/at-least-once-delivery-and-idempotency"
                  className="text-orange-400 underline underline-offset-4 hover:text-orange-300"
                >
                  Read the idempotency guide →
                </Link>
              </p>
            </section>

            <section id="why" className="scroll-mt-24 space-y-5">
              <div className="font-mono text-xs uppercase tracking-wider text-orange-400">
                02 / Failure resilience
              </div>
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-50 sm:text-3xl">
                What happens when a downstream endpoint returns 503?
              </h2>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <article className="rounded-2xl border border-zinc-800 bg-[#111114] p-6">
                  <div className="font-mono text-[10px] uppercase text-zinc-500">
                    Without Hookstride
                  </div>
                  <h3 className="mt-2 text-base font-semibold text-zinc-100">
                    Maintain custom delivery plumbing
                  </h3>
                  <p className="mt-2 text-sm leading-relaxed text-zinc-400">
                    Operate outbox workers, retry timers, signature rotation,
                    incident logs, and manual replay scripts per service.
                  </p>
                </article>
                <article className="rounded-2xl border border-orange-500/30 bg-[#111114] p-6">
                  <div className="font-mono text-[10px] uppercase text-orange-400">
                    With Hookstride
                  </div>
                  <h3 className="mt-2 text-base font-semibold text-zinc-100">
                    Focus on domain state transitions
                  </h3>
                  <p className="mt-2 text-sm leading-relaxed text-zinc-400">
                    Publish one authenticated event, inspect attempt telemetry,
                    and let retries plus DLQ replay absorb transient outages.
                  </p>
                </article>
              </div>
            </section>

            <section id="use-cases" className="scroll-mt-24 space-y-5">
              <div className="font-mono text-xs uppercase tracking-wider text-orange-400">
                03 / Production workloads
              </div>
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-50 sm:text-3xl">
                Built for decoupled, event-driven boundaries
              </h2>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                {USE_CASES.map((item) => (
                  <article
                    key={item.title}
                    className="rounded-2xl border border-zinc-800 bg-[#111114] p-6"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-[10px] uppercase text-zinc-500">
                        {item.eyebrow}
                      </span>
                      <code className="rounded bg-[#09090b] px-2 py-0.5 font-mono text-[11px] text-orange-300">
                        {item.endpoint}
                      </code>
                    </div>
                    <h3 className="mt-3 text-base font-semibold text-zinc-100">
                      {item.title}
                    </h3>
                    <p className="mt-2 text-sm leading-relaxed text-zinc-400">
                      {item.body}
                    </p>
                  </article>
                ))}
              </div>
            </section>

            <section id="flow" className="public-lifecycle-flow scroll-mt-24 space-y-5">
              <div className="font-mono text-xs uppercase tracking-wider text-orange-400">
                04 / Event lifecycle
              </div>
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-50 sm:text-3xl">
                Following a single event from commit to receipt
              </h2>
              <ol className="space-y-3">
                {FLOW_STEPS.map((item) => (
                  <li
                    key={item.step}
                    className="flex gap-4 rounded-xl border border-zinc-800 bg-[#111114] p-4"
                  >
                    <span className="font-mono text-xs font-semibold text-orange-400">
                      {item.step}
                    </span>
                    <div className="space-y-1">
                      <h3 className="text-sm font-semibold text-zinc-100">
                        {item.title}
                      </h3>
                      <p className="text-xs leading-relaxed text-zinc-400 sm:text-sm">
                        {item.detail}
                      </p>
                    </div>
                  </li>
                ))}
              </ol>
            </section>

            <section id="realtime" className="scroll-mt-24 space-y-4">
              <div className="font-mono text-xs uppercase tracking-wider text-orange-400">
                05 / Service isolation
              </div>
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-50 sm:text-3xl">
                Keep upstream producers and downstream consumers independent
              </h2>
              <p className="text-sm leading-relaxed text-zinc-300 sm:text-base">
                Emit events after business state is committed so slow or
                failing consumers need not block the originating checkout, auth, or core API request.
              </p>
            </section>

            <section id="responsibilities" className="scroll-mt-24 space-y-5">
              <div className="font-mono text-xs uppercase tracking-wider text-orange-400">
                06 / Shared responsibility
              </div>
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-50 sm:text-3xl">
                What your application owns vs. what Hookstride operates
              </h2>
              <div className="overflow-x-auto rounded-2xl border border-zinc-800" tabIndex={0} aria-label="Scrollable comparison table">
                <table className="w-full text-left text-xs sm:text-sm">
                  <thead className="border-b border-zinc-800 bg-[#111114] font-mono text-[11px] uppercase text-zinc-400">
                    <tr>
                      <th className="px-4 py-3">Responsibility</th>
                      <th className="px-4 py-3">Your application</th>
                      <th className="px-4 py-3">Hookstride</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800/70 bg-[#09090b] text-zinc-300">
                    {RESPONSIBILITY_ROWS.map((r) => (
                      <tr key={r.task}>
                        <td className="px-4 py-3">{r.task}</td>
                        <td className="px-4 py-3 font-mono text-xs text-zinc-200">
                          {r.app}
                        </td>
                        <td className="px-4 py-3 font-mono text-xs text-orange-300">
                          {r.hookstride}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            <section id="credentials" className="scroll-mt-24 space-y-5">
              <div className="font-mono text-xs uppercase tracking-wider text-orange-400">
                07 / Credential boundaries
              </div>
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-50 sm:text-3xl">
                Keep provider API keys, signing secrets, and project keys isolated
              </h2>
              <div className="overflow-x-auto rounded-2xl border border-zinc-800" tabIndex={0} aria-label="Scrollable comparison table">
                <table className="w-full text-left text-xs sm:text-sm">
                  <thead className="border-b border-zinc-800 bg-[#111114] font-mono text-[11px] uppercase text-zinc-400">
                    <tr>
                      <th className="px-4 py-3">Credential</th>
                      <th className="px-4 py-3">Recommended placement</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800/70 bg-[#09090b] text-zinc-300">
                    {CREDENTIAL_ROWS.map((r) => (
                      <tr key={r.credential}>
                        <td className="px-4 py-3 font-mono text-xs text-zinc-100">
                          {r.credential}
                        </td>
                        <td className="px-4 py-3 text-zinc-400">{r.placement}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            <section id="setup" className="scroll-mt-24 space-y-5">
              <div className="font-mono text-xs uppercase tracking-wider text-orange-400">
                08 / First delivery
              </div>
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-50 sm:text-3xl">
                From workspace setup to your first verified event
              </h2>
              <ol className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {[
                  "Expose an HTTPS POST receiver that returns 2xx after durable acceptance.",
                  "Register the destination URL and save its one-time signing secret.",
                  "Create a project API key in Dashboard → API keys (server-side only).",
                  "POST to /api/v2/events/ with an Idempotency-Key and test failure replay.",
                ].map((step, i) => (
                  <li
                    key={step}
                    className="rounded-xl border border-zinc-800 bg-[#111114] p-4 text-sm text-zinc-300"
                  >
                    <span className="mr-2 font-mono text-xs text-orange-400">
                      0{i + 1}
                    </span>
                    {step}
                  </li>
                ))}
              </ol>
              <div className="flex flex-wrap gap-3 pt-1">
                <Link
                  href="/docs#quickstart"
                  className="rounded-lg bg-orange-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 hover:bg-orange-400"
                >
                  Sending examples →
                </Link>
                <Link
                  href="/login?signup=1"
                  className="rounded-lg border border-zinc-800 bg-[#111114] px-4 py-2.5 text-sm font-medium text-zinc-200 hover:border-zinc-700"
                >
                  Create workspace →
                </Link>
              </div>
            </section>

            <section id="questions" className="scroll-mt-24 space-y-5">
              <div className="font-mono text-xs uppercase tracking-wider text-orange-400">
                09 / Technical FAQ
              </div>
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-50 sm:text-3xl">
                Questions engineering teams ask first
              </h2>
              <div className="divide-y divide-zinc-800 rounded-2xl border border-zinc-800 bg-[#111114]">
                {FAQ_ITEMS.map((item) => (
                  <details key={item.q} className="group p-5">
                    <summary className="cursor-pointer list-none text-sm font-semibold text-zinc-100 marker:hidden">
                      <span className="flex items-center justify-between gap-4">
                        <span>{item.q}</span>
                        <span className="font-mono text-xs text-orange-400 transition-transform group-open:rotate-45">
                          +
                        </span>
                      </span>
                    </summary>
                    <p className="mt-3 text-sm leading-relaxed text-zinc-400">
                      {item.a}
                    </p>
                  </details>
                ))}
              </div>
            </section>
          </div>
        </div>

        <section className="border-t border-zinc-800/80 bg-[#0c0c0f] py-14">
          <div className="mx-auto flex max-w-6xl flex-col items-start justify-between gap-6 px-6 sm:flex-row sm:items-center">
            <div>
              <div className="font-mono text-xs uppercase tracking-wider text-orange-400">
                Ready to build
              </div>
              <h2 className="mt-1 text-2xl font-semibold text-zinc-50">
                Connect your application. Ship your first event.
              </h2>
            </div>
            <Link
              href="/docs#quickstart"
              className="rounded-lg bg-orange-500 px-5 py-3 text-sm font-semibold text-zinc-950 transition-colors hover:bg-orange-400"
            >
              Read the integration guide →
            </Link>
          </div>
        </section>
        <div className="mx-auto max-w-6xl px-6 pb-10"><Link className="text-sm text-orange-400 underline" href="/docs#payload-transformation">See how payload formats work</Link></div>
      </main>
    </PublicShell>
  );
}