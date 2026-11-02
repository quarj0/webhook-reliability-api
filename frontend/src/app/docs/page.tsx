import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Developer documentation",
  description: "Hookstride API quickstart, signatures, retries and project setup.",
};

const createEndpoint = "curl -X POST 'https://api.example.com/api/v1/endpoints/' \\\n  -H \"Authorization: Bearer $HOOKSTRIDE_API_KEY\" \\\n  -H \"Content-Type: application/json\" \\\n  -d '{\"name\":\"Booking receiver\",\"url\":\"https://your-app.example.com/webhooks/hookstride\"}'";
const sendEvent = "curl -X POST 'https://api.example.com/api/v1/events/' \\\n  -H \"Authorization: Bearer $HOOKSTRIDE_API_KEY\" \\\n  -H \"Content-Type: application/json\" \\\n  -H \"Idempotency-Key: booking-BK-1042-confirmed\" \\\n  -d '{\"endpoint\":\"DESTINATION_UUID\",\"event_type\":\"booking.confirmed\",\"payload\":{\"booking_id\":\"BK-1042\"}}'";

function Example({ children }: { children: string }) {
  return <pre className="mt-5 overflow-x-auto rounded-xl bg-slate-950 p-5 text-sm leading-7">
    <code>{children}</code>
  </pre>;
}

const sections = [
  ["#quickstart", "Quickstart"], ["#authentication", "API keys"],
  ["#receive-webhooks", "Signatures"], ["#retries", "Retries"],
  ["#ingress", "Incoming gateway"], ["#control", "Account API"],
];

export default function DocsPage() {
  return <div className="min-h-screen">
    <header className="wrap flex flex-wrap items-center gap-5 py-7">
      <Link href="/" className="brand mr-auto">HOOKSTRIDE<span>.</span></Link>
      <Link href="/how-it-works" className="text-sm">How it works</Link>
      <Link href="/dashboard" className="btn secondary">Dashboard</Link>
    </header>
    <main className="wrap pb-24">
      <p className="mb-4 mt-12 text-sm font-semibold uppercase tracking-widest text-emerald-300">
        Developer documentation · v1</p>
      <h1 className="text-4xl font-bold tracking-tight md:text-5xl">Build dependable webhook delivery</h1>
      <p className="muted mt-5 max-w-3xl text-lg leading-8">Hookstride stores your event, delivers
        a signed HTTP request to a configured receiver, retries transient failures and preserves
        delivery history. Your application owns the business logic.</p>
      <nav aria-label="Documentation sections" className="mt-10 flex flex-wrap gap-3 text-sm">
        {sections.map(([href, label]) => <a className="btn secondary" href={href} key={href}>{label}</a>)}
      </nav>
      <section id="quickstart" className="mt-14 max-w-4xl space-y-7">
        <h2 className="text-2xl font-bold">Send your first event</h2>
        <div className="panel p-7"><h3 className="text-lg font-semibold">1. Create a receiver destination</h3>
          <p className="muted mt-2 leading-7">In your dashboard, create a project and register
            a public HTTPS receiver. Save the destination signing secret in the receiving backend.</p>
          <Example>{createEndpoint}</Example></div>
        <div className="panel p-7"><h3 className="text-lg font-semibold">2. Issue a project API key</h3>
          <p className="muted mt-2 leading-7">Create a key in the project dashboard. The raw key
            is displayed once; keep it in your sending backend&apos;s secret configuration, not in
            browser JavaScript.</p></div>
        <div className="panel p-7"><h3 className="text-lg font-semibold">3. Send an event</h3>
          <p className="muted mt-2 leading-7">Use an idempotency key to prevent accidental
            duplicates when your application retries the request.</p>
          <Example>{sendEvent}</Example>
          <p className="muted mt-4 text-sm">Event persistence happens before asynchronous delivery.
            A successful API response does not mean the receiver has already processed the event.</p></div>
      </section>
      <section id="authentication" className="mt-14 max-w-4xl">
        <h2 className="text-2xl font-bold">Authentication and project isolation</h2>
        <p className="muted mt-4 leading-7">Use <code>Authorization: Bearer YOUR_PROJECT_API_KEY</code>
          for <code>/api/v1/</code> requests. Each key belongs to one project. The
          <code> /control/v1/</code> account API instead uses a separate, short-lived control token.</p>
      </section>
      <section id="receive-webhooks" className="mt-14 max-w-4xl">
        <h2 className="text-2xl font-bold">Validate received webhook signatures</h2>
        <p className="muted mt-4 leading-7">Hookstride supplies
          <code> X-Webhook-Id</code>, <code>X-Webhook-Event</code>,
          <code> X-Webhook-Timestamp</code> and <code>X-Webhook-Signature</code>. Verify
          the exact raw request body with HMAC-SHA256 using the shared destination signing secret.
          Reject stale timestamps and compare signatures in constant time.</p>
        <Example>{"expected = 'v1=' + HMAC_SHA256_HEX(secret, timestamp + '.' + raw_body)\nconstant_time_compare(expected, received_signature)"}</Example>
        <p className="muted mt-4 leading-7">Check that the signed JSON event ID matches the
          delivery ID header. Use the verified event ID for deduplication because Hookstride
          intentionally uses at-least-once delivery.</p>
      </section>
      <section id="retries" className="mt-14 max-w-4xl">
        <h2 className="text-2xl font-bold">Delivery attempts, retries and replay</h2>
        <p className="muted mt-4 leading-7">Hookstride retries network failures and HTTP 408,
          409, 425, 429 and 5xx responses with backoff. Other 4xx failures are generally terminal.
          Inspect delivery attempts and errors in your dashboard. Replaying a terminal event creates
          a new event and counts toward your project quota.</p>
      </section>
      <section id="ingress" className="mt-14 max-w-4xl">
        <h2 className="text-2xl font-bold">Connect incoming providers</h2>
        <p className="muted mt-4 leading-7">When ingress is enabled, you can verify incoming
          custom, Paystack, GitHub or Stripe webhooks and route their events to your destinations.
          Create a source, attach event rules or trusted reference bindings, and protect each secret.
          Stripe provides its <code>whsec_</code> secret only after the source URL is registered.</p>
      </section>
      <section id="control" className="mt-14 max-w-4xl">
        <h2 className="text-2xl font-bold">Account API authentication</h2>
        <p className="muted mt-4 leading-7">Begin with
          <code> POST /control/v1/auth/email/start/</code> and finish email verification with
          <code> POST /control/v1/auth/email/verify/</code>. Owners and administrators must
          complete authenticator or recovery-code MFA before privileged API access.
          The dashboard handles this challenge securely.</p>
      </section>
      <div className="mt-14 flex flex-wrap gap-3">
        <Link href="/docs/reference" className="btn secondary">Complete API reference</Link>
        <Link href="/dashboard" className="btn">Open dashboard</Link>
        <Link href="/support" className="btn secondary">Get support</Link></div>
    </main>
  </div>;
}
