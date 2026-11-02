import type { Metadata } from "next";
import Link from "next/link";
import { DocsShell } from "@/components/docs-shell";

export const metadata: Metadata = {
  title: "Developer documentation",
  description: "Hookstride documentation for signed webhook event delivery, retries, security and project setup.",
};

const receiver = `curl -X POST 'https://api.example.com/api/v1/endpoints/' \\
  -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"name":"Booking receiver","url":"https://your-app.example.com/webhooks/hookstride"}'`;
const send = `curl -X POST 'https://api.example.com/api/v1/events/' \\
  -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" \\
  -H "Content-Type: application/json" \\
  -H "Idempotency-Key: booking-BK-1042-confirmed" \\
  -d '{"endpoint":"DESTINATION_UUID","event_type":"booking.confirmed","payload":{"booking_id":"BK-1042"}}'`;
const code = `import hashlib
import hmac

# Verify the original raw body, not parsed/re-serialized JSON.
expected = "v1=" + hmac.new(
    signing_secret.encode(),
    timestamp.encode() + b"." + raw_body,
    hashlib.sha256,
).hexdigest()
if not hmac.compare_digest(expected, signature):
    raise ValueError("Invalid signature")`;

function CodeBlock({ id, children }: { id: string; children: string }) {
  return <div className="hs-doc-code">
    <div className="hs-doc-code-head"><span>TERMINAL / EXAMPLE</span><button type="button"
      className="mini-copy" data-copy-target={id}>Copy</button></div>
    <pre><code id={id}>{children}</code></pre>
  </div>;
}
function SectionHead({ kicker, title, children }: { kicker: string; title: string; children?: React.ReactNode }) {
  return <div className="section-heading"><div><span className="section-overline">{kicker}</span>
    <h2>{title}</h2>{children&&<p>{children}</p>}</div></div>;
}
export default function DocsPage() {
  return <DocsShell>
    <main id="main" className="hs-docs-main">
      <section id="overview" className="hero">
        <div className="hero-copy">
          <div className="eyebrow"><span className="eyebrow-line"/> BUILD WITHOUT THE DELIVERY HEADACHE</div>
          <h1>Every event.<br/><em>Accounted for.</em></h1>
          <p>From chat notification triggers to booking confirmations and SaaS workflows: send an event with one API request. We handle signing, retries, delivery history, and recovery in the background.</p>
          <div className="hero-actions">
            <Link className="btn-primary" href="/login">Create free account <span aria-hidden="true">→</span></Link>
            <Link className="btn-outline" href="/how-it-works">What is Hookstride? <span aria-hidden="true">↗</span></Link>
          </div>
          <div className="hero-features"><span><b>✓</b> HMAC signing</span><span><b>✓</b> Automatic retries</span><span><b>✓</b> Event replay</span></div>
        </div>
        <div className="hero-art" aria-hidden="true">
          <div className="art-orbit orbit-one"/><div className="art-orbit orbit-two"/>
          <div className="art-card art-event"><span className="art-kicker">01 / EVENT ACCEPTED</span>
            <span className="art-event-name">booking.confirmed</span>
            <span className="art-mini">POST /api/v1/events/</span></div>
          <div className="art-connector"><i/><i/><i/></div>
          <div className="art-card art-delivered"><span className="art-success">● 200 OK</span>
            <span>Webhook delivered</span><small>Signed · Attempt 1 · 110 ms</small></div>
          <span className="art-plus plus-one">+</span><span className="art-plus plus-two">+</span>
        </div>
      </section>
      <div className="main-inner">
        <section className="intro-strip" aria-label="Service details">
          <div><span className="strip-label">API VERSION</span><code>v1</code></div>
          <div><span className="strip-label">DELIVERY</span><strong>Signed HTTP requests</strong></div>
          <div><span className="strip-label">STATUS</span><strong>Asynchronous</strong></div>
        </section>
        <section className="doc-section" id="concepts">
          <SectionHead kicker="BEFORE YOU BUILD" title="Build dependable webhook delivery">
            One delivery infrastructure for application events—not a product tied to payments, a particular framework or industry.
          </SectionHead>
          <div className="guide-grid hs-doc-grid">
            <article className="info-card"><span className="kicker">WHAT</span><h3>Webhook delivery infrastructure</h3><p>Hookstride accepts custom events, stores them, and delivers signed HTTP POST requests to your destinations. Eligible failures are retried and attempts recorded.</p></article>
            <article className="info-card"><span className="kicker">WHY</span><h3>Receivers are not always available</h3><p>When receivers time out or return errors, Hookstride schedules retries instead of silently dropping business events.</p></article>
            <article className="info-card"><span className="kicker">HOW</span><h3>Send, sign &amp; deliver</h3><p>Create a destination, issue a project API key, then submit an event. Monitor each attempt and replay when needed.</p></article>
          </div>
        </section>
        <section className="doc-section" id="event-use-cases">
          <SectionHead kicker="BUSINESS EVENTS" title="Use Hookstride for any backend event">
            Your systems decide what constitutes an event and how to process it.
          </SectionHead>
          <div className="guide-grid hs-doc-grid">
            {[
              ["MESSAGING","message.created","Notify a downstream push or email service when a message is saved."],
              ["BOOKINGS","booking.confirmed","Trigger fulfillment or scheduling when a reservation changes state."],
              ["SAAS","task.updated","Send workflow changes to other backend integrations."],
              ["COMMERCE","order.paid","Notify your services after the source confirms payment."],
            ].map(([label,event,description])=><article className="info-card" key={event}>
              <span className="kicker">{label}</span><h3><code>{event}</code></h3><p>{description}</p></article>)}
          </div>
        </section>
        <section className="doc-section" id="realtime-boundary">
          <SectionHead kicker="WHEN TO USE IT" title="Delivery when an event matters">
            Hookstride handles transport, not your application's business logic. Your receiver remains responsible for verifying signatures and processing duplicate deliveries safely.
          </SectionHead>
          <div className="guide-grid hs-doc-grid">
            <article className="info-card"><span className="kicker">YOUR BACKEND</span><h3>Defines the event</h3><p>Commit the business action, then submit an event to Hookstride.</p></article>
            <article className="info-card"><span className="kicker">HOOKSTRIDE</span><h3>Delivers and retries</h3><p>Store the event, sign HTTP requests, monitor attempts and retry eligible failures.</p></article>
          </div>
        </section>
        <section className="doc-section" id="quickstart">
          <SectionHead kicker="YOUR FIRST EVENT" title="Send your first event">
            Follow the same three steps used in the production dashboard.
          </SectionHead>
          <div className="hs-doc-steps">
            <article className="info-card"><span className="kicker">STEP 01</span><h3>Create a receiver destination</h3>
              <p>Create a project and register your HTTPS webhook receiver. Save its signing secret in your receiving backend.</p>
              <CodeBlock id="code-receiver">{receiver}</CodeBlock></article>
            <article className="info-card"><span className="kicker">STEP 02</span><h3>Issue a project API key</h3>
              <p>Create the API key in your dashboard. The raw key appears once; store it server-side, never in browser JavaScript.</p>
              <Link href="/dashboard" className="btn-outline">Open dashboard ↗</Link></article>
            <article className="info-card" id="send-events"><span className="kicker">STEP 03</span><h3>Send an event</h3>
              <p>Add an idempotency key to avoid duplicates if your backend retries an HTTP request.</p>
              <CodeBlock id="code-send">{send}</CodeBlock>
              <p>A successful API response means the event was accepted; it does not guarantee immediate receiver processing.</p>
            </article>
          </div>
        </section>
        <section className="doc-section" id="receive-webhooks">
          <SectionHead kicker="RECEIVING WEBHOOKS" title="Validate signed incoming requests">
            Verify the raw request body and timestamp using the per-destination signing secret.
          </SectionHead>
          <div className="info-card"><h3>Signature and delivery headers</h3>
            <p>Read <code>X-Webhook-Id</code>, <code>X-Webhook-Event</code>, <code>X-Webhook-Timestamp</code>, and <code>X-Webhook-Signature</code>. Compare the HMAC-SHA256 signature in constant time. Reject stale timestamps and deduplicate by event ID.</p>
            <CodeBlock id="code-signature">{code}</CodeBlock>
          </div>
        </section>
        <section className="doc-section" id="provider-credentials">
          <SectionHead kicker="OPTIONAL INTEGRATIONS" title="Connect external providers">
            Incoming webhooks from Paystack, Stripe, GitHub and custom systems can be verified and routed to your destinations.
          </SectionHead>
          <div className="guide-grid hs-doc-grid">
            <article className="info-card"><span className="kicker">PAYSTACK / STRIPE</span><h3>Provider signing secrets</h3><p>Set the provider's webhook signing secret on its incoming source. Keep payment API credentials on the originating service.</p></article>
            <article className="info-card"><span className="kicker">GITHUB / CUSTOM</span><h3>Verify the raw payload</h3><p>Register the exact incoming callback URL and verification secret with your upstream provider.</p></article>
          </div>
        </section>
        <section className="doc-section" id="authentication">
          <SectionHead kicker="SECURITY & KEYS" title="Authentication and project isolation">
            Do not mix project API keys with control-session credentials.
          </SectionHead>
          <div className="info-card"><p>For <code>/api/v1/</code> requests, use <code>Authorization: Bearer YOUR_PROJECT_API_KEY</code>. Account API sessions use a short-lived control token after email-code verification and privileged MFA.</p>
            <p>Begin with <code>POST /control/v1/auth/email/start/</code>, verify using <code>POST /control/v1/auth/email/verify/</code>, then complete MFA when required.</p></div>
        </section>
        <section className="doc-section" id="inbound-routing">
          <SectionHead kicker="INCOMING GATEWAY" title="Route incoming provider events">
            Attach routing rules, JSON selectors or verified reference bindings to an incoming source. Rules only operate when ingress is enabled.
          </SectionHead>
        </section>
        <section className="doc-section" id="webhook-security">
          <SectionHead kicker="RELIABLE BY DESIGN" title="Signing, retries &amp; replay">
            Hookstride retries network errors and eligible transient HTTP failures with backoff. Manual replay creates a new event that counts toward your quota. Receivers must handle at-least-once delivery.
          </SectionHead>
          <div className="guide-grid hs-doc-grid">
            <article className="info-card"><span className="kicker">SIGNATURES</span><h3>Authenticate deliveries</h3><p>Verify the exact raw request and destination signing secret before processing.</p></article>
            <article className="info-card"><span className="kicker">RETRIES</span><h3>Temporary failures recover</h3><p>Inspect response statuses and individual delivery attempts from your dashboard.</p></article>
          </div>
        </section>
        <section className="doc-section" id="reference">
          <SectionHead kicker="API REFERENCE" title="Browse the complete endpoint catalog">
            Inspect request formats, authentication requirements and example responses.
          </SectionHead>
          <Link href="/docs/reference" className="btn-primary">Open complete API reference <span aria-hidden="true">→</span></Link>
        </section>
      </div>
    </main>
  </DocsShell>;
}
