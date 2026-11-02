import type { Metadata } from "next";
import Link from "next/link";
import { DocsShell } from "@/components/docs-shell";
import { ReferenceContent } from "@/components/docs-reference-content";
import { docsApiBaseUrl } from "@/lib/docs-api-base";
import { djangoDocsExamples } from "@/data/django-docs-examples";

export const metadata: Metadata = {
  title: "Developer documentation",
  description: "Hookstride documentation for signed webhook event delivery, retries, security and project setup.",
};

const receiver = `curl -X POST 'https://api.example.com/api/v1/endpoints/' \\
  -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"name":"Booking receiver","url":"https://your-app.example.com/webhooks/hookstride"}'`;
function productionExample(id: keyof typeof djangoDocsExamples, baseUrl: string) {
  return djangoDocsExamples[id].replaceAll("__HOOKSTRIDE_BASE_URL__", baseUrl);
}

function CodeBlock({ id, children }: { id: string; children: string }) {
  return <pre className="guide-code"><code id={id}>{children}</code></pre>;
}
function SectionHead({ kicker, title, children }: { kicker: string; title: string; children?: React.ReactNode }) {
  return <div className="section-heading"><div><span className="section-overline">{kicker}</span>
    <h2>{title}</h2>{children&&<p>{children}</p>}</div></div>;
}
export default async function DocsPage() {
  const baseUrl = await docsApiBaseUrl();
  return <DocsShell reference>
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
          <div><span className="strip-label">BASE URL</span>
            <code id="base-url">{baseUrl}</code>
            <button type="button" className="mini-copy" data-copy-target="base-url" aria-label="Copy base URL">Copy</button>
          </div>
        </section>
        <section className="doc-section" id="concepts">
          <SectionHead kicker="BEFORE YOU BUILD" title="What is Hookstride, and when should you use it?">
            One transport and retry layer for application events—not a product tied to payments, framework, or industry.
          </SectionHead>
          <div className="guide-grid">
            <article className="info-card"><span className="kicker">WHAT</span>
              <h3>Webhook delivery infrastructure</h3>
              <p>Hookstride accepts custom events such as booking.confirmed, message.created or task.updated, stores them, and delivers signed HTTP POST requests to your registered destinations. Eligible failures are retried and attempts are recorded.</p>
            </article>
            <article className="info-card"><span className="kicker">WHY</span>
              <h3>Receivers are not always available</h3>
              <p>When a downstream service times out or returns a transient error, you should not need to build your own queue, retry scheduler, and delivery dashboard.</p>
            </article>
          </div>
          <div className="guide-flow" aria-label="Webhook event flow">
            <span><strong>Your backend</strong><small>Creates the event</small></span><b aria-hidden="true">→</b>
            <span><strong>Hookstride</strong><small>Persists, signs and retries</small></span><b aria-hidden="true">→</b>
            <span><strong>Receiver</strong><small>Verifies and processes</small></span>
          </div>
          <p className="muted-caption"><strong>Your responsibility:</strong> decide when events happen, create or choose receiving endpoints, verify delivery signatures, and process events idempotently. <strong>Hookstride&apos;s responsibility:</strong> reliably attempt delivery and show you the outcome. <Link href="/how-it-works" className="guide-link">Read the plain-English explanation →</Link></p>
        </section>
        <section className="doc-section" id="event-use-cases">
          <SectionHead kicker="BUSINESS EVENTS" title="Use Hookstride for any backend event">
            Your systems decide what constitutes an event and how to process it.
          </SectionHead>
          <div className="guide-grid">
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
          <SectionHead kicker="GET STARTED" title="Integrate in three steps">
            Everything you need to send your first webhook.
          </SectionHead>
          <div className="steps">
            <article className="step"><span className="step-number">01</span>
              <div className="step-icon">◎</div><h3>Create an account</h3>
              <p>We create your project automatically.</p>
              <Link href="/login?signup=1">Create your workspace <span aria-hidden="true">→</span></Link>
            </article>
            <article className="step"><span className="step-number">02</span>
              <div className="step-icon">↗</div><h3>Add a destination</h3>
              <p>Create or choose a POST receiver (not your homepage), then enter its public URL.</p>
              <Link href="/dashboard">Add your URL <span aria-hidden="true">→</span></Link>
            </article>
            <article className="step"><span className="step-number">03</span>
              <div className="step-icon">⌘</div><h3>Generate a key &amp; send</h3>
              <p>Copy your API key, then send your first event with one request.</p>
              <Link href="/dashboard">Get your key <span aria-hidden="true">→</span></Link>
            </article>
          </div>
        </section>
        <section className="doc-section" id="send-events">
          <SectionHead kicker="SENDING" title="Send an event from your backend">
            Your server calls Hookstride after the business action succeeds. Keep credentials out of the browser and mobile app.
          </SectionHead>
          <div className="info-card">
            <h3>Before you send</h3>
            <p>Create a destination under <Link className="guide-link" href="/dashboard">Destinations</Link>. Save the returned endpoint UUID and signing secret. Then create an API key under <Link className="guide-link" href="/dashboard">API keys</Link>.</p>
            <p>Set <code>HOOKSTRIDE_API_KEY</code> and <code>HOOKSTRIDE_ENDPOINT_ID</code> in your server&apos;s environment. The endpoint UUID identifies which destination receives this event; it is different from your API key.</p>
          </div>
          <h3 className="guide-subheading">cURL: create a receiver destination <button type="button" className="mini-copy" data-copy-target="code-receiver" aria-label="Copy receiver cURL example">Copy</button></h3>
          <CodeBlock id="code-receiver">{receiver.replaceAll("https://api.example.com", baseUrl)}</CodeBlock>
          <h3 className="guide-subheading">cURL: send a booking-confirmed event <button type="button" className="mini-copy" data-copy-target="guide-send-curl" aria-label="Copy sending cURL example">Copy</button></h3>
          <CodeBlock id="guide-send-curl">{productionExample("guide-send-curl", baseUrl)}</CodeBlock>
          <h3 className="guide-subheading">Python / Django backend <button type="button" className="mini-copy" data-copy-target="guide-send-python" aria-label="Copy Python / Django backend example">Copy</button></h3>
          <CodeBlock id="guide-send-python">{productionExample("guide-send-python", baseUrl)}</CodeBlock>
          <h3 className="guide-subheading">JavaScript / Node.js backend <button type="button" className="mini-copy" data-copy-target="guide-send-javascript" aria-label="Copy JavaScript backend example">Copy</button></h3>
          <CodeBlock id="guide-send-javascript">{productionExample("guide-send-javascript", baseUrl)}</CodeBlock>
          <p className="muted-caption">Call this only after the booking is confirmed and committed. For critical events, use a durable outbox in your own database so a temporary network failure while calling Hookstride can be retried safely.</p>
        </section>
        <section className="doc-section" id="receive-webhooks">
          <SectionHead kicker="RECEIVING" title="Build the destination that gets the webhook">
            Hookstride sends signed HTTP POST requests to a URL you control. The destination is a receiving route—not your homepage or Hookstride&apos;s API.
          </SectionHead>
          <div className="info-card">
            <h3>Example: an online store receiver</h3>
            <p>If your website is <code>shop.example</code>, you might implement <code>https://api.shop.example/webhooks/hookstride/</code> in your backend. This is an illustrative URL: Hookstride cannot create the route in your application.</p>
            <p>When registering a destination, save its <strong>one-time signing secret</strong> on the receiving server as <code>HOOKSTRIDE_SIGNING_SECRET</code>. This secret is <strong>not</strong> your project API key.</p>
          </div>
          <h3 className="guide-subheading">1. Django model: durable, duplicate-safe receipt <button type="button" className="mini-copy" data-copy-target="guide-receive-django-model" aria-label="Copy Django receipt model">Copy</button></h3>
          <CodeBlock id="guide-receive-django-model">{productionExample("guide-receive-django-model", baseUrl)}</CodeBlock>
          <h3 className="guide-subheading">2. Django view: verify before accepting <button type="button" className="mini-copy" data-copy-target="guide-receive-django-view" aria-label="Copy Django receiver view">Copy</button></h3>
          <CodeBlock id="guide-receive-django-view">{productionExample("guide-receive-django-view", baseUrl)}</CodeBlock>
          <h3 className="guide-subheading">3. Django URL <button type="button" className="mini-copy" data-copy-target="guide-receive-django-url" aria-label="Copy Django receiver URL">Copy</button></h3>
          <CodeBlock id="guide-receive-django-url">{productionExample("guide-receive-django-url", baseUrl)}</CodeBlock>
          <p className="muted-caption">This example <strong>durably accepts</strong> a verified event; it does not send tickets or emails by itself. Add a worker to process pending receipts and mark them processed after your business operation succeeds. Make that operation idempotent, recover unprocessed receipts, and return HTTP 5xx when you cannot safely persist the event.</p>
          <details className="guide-framework">
            <summary>FastAPI / Python receiver example</summary>
            <p>This verifies a delivery but still needs a durable, unique-ID receipt store and background processor before production use.</p>
            <button type="button" className="mini-copy" data-copy-target="guide-receive-fastapi" aria-label="Copy FastAPI receiver">Copy</button>
            <CodeBlock id="guide-receive-fastapi">{productionExample("guide-receive-fastapi", baseUrl)}</CodeBlock>
          </details>
          <details className="guide-framework">
            <summary>Express / Node.js receiver example</summary>
            <p>Verify the raw body and signature before processing. Add a durable receipt store for production.</p>
            <button type="button" className="mini-copy" data-copy-target="guide-receive-express" aria-label="Copy Express receiver">Copy</button>
            <CodeBlock id="guide-receive-express">{productionExample("guide-receive-express", baseUrl)}</CodeBlock>
          </details>
          <details className="guide-framework">
            <summary>Laravel / PHP receiver example</summary>
            <p>Validate the timestamp, raw body and HMAC using the destination signing secret.</p>
            <button type="button" className="mini-copy" data-copy-target="guide-receive-laravel" aria-label="Copy Laravel receiver">Copy</button>
            <CodeBlock id="guide-receive-laravel">{productionExample("guide-receive-laravel", baseUrl)}</CodeBlock>
          </details>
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
        <ReferenceContent embedded/>
      </div>
    </main>
  </DocsShell>;
}
