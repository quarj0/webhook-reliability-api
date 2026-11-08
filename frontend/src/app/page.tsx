import type { Metadata } from "next";
import { PublicShell } from "@/components/public-shell";

export const metadata: Metadata = {
  title: "Webhook Routing, Retries, and Delivery Tracking",
  description:
    "Receive and route verified webhooks from supported providers, or send custom events from your backend. Track signed deliveries, retries, and failures in Hookstride.",
  alternates: { canonical: "/" },
};

export default function HomePage() {
  return (
    <PublicShell>
      <main id="main">
        <section className="hero">
          <div className="container hero-grid">
            <div className="hero-copy">
              <span className="eyebrow">
                <span className="signal" aria-hidden="true"></span> BUILT FOR
                DEPENDABLE SYSTEMS
              </span>
              <h1>
                Your events.
                <br />
                <em>Delivered reliably.</em>
              </h1>
              <p>
                Route verified webhooks from supported providers to your apps,
                or send events directly from your backend. Hookstride handles
                signed delivery, automatic retries for eligible failures, and
                delivery tracking.
              </p>
              <div className="hero-buttons">
                <a className="button button-dark" href="/login">
                  Create a workspace <span aria-hidden="true">→</span>
                </a>
                <a className="button button-outline" href="/how-it-works">
                  What is Hookstride? <span aria-hidden="true">↗</span>
                </a>
              </div>
              <div className="hero-points">
                <span>✓ Signed delivery</span>
                <span>✓ Idempotent ingestion</span>
                <span>✓ Automatic retries</span>
              </div>
            </div>
            <div
              className="delivery-preview"
              role="img"
              aria-label="Example delivery flow: event accepted, queued, and successfully delivered"
            >
              <div className="preview-top">
                <span className="preview-kicker">DELIVERY FLOW</span>
                <span className="preview-live">
                  <i></i> Sample event
                </span>
              </div>
              <div className="preview-event">
                <div className="event-icon">↗</div>
                <div>
                  <small>EVENT</small>
                  <strong>task.updated</strong>
                  <span>event_01 / accepted</span>
                </div>
                <span className="step-check">✓</span>
              </div>
              <div className="preview-connector" aria-hidden="true"></div>
              <div className="preview-event">
                <div className="event-icon">⟳</div>
                <div>
                  <small>QUEUE</small>
                  <strong>Ready for delivery</strong>
                  <span>Reliable, asynchronous processing</span>
                </div>
                <span className="step-check">✓</span>
              </div>
              <div className="preview-connector" aria-hidden="true"></div>
              <div className="preview-event success">
                <div className="event-icon">✓</div>
                <div>
                  <small>DESTINATION</small>
                  <strong>Webhook delivered</strong>
                  <span>200 OK / signed request</span>
                </div>
                <span className="status-pill">Delivered</span>
              </div>
              <p className="preview-caption">
                Illustrative delivery sequence. Actual attempts and timings
                vary.
              </p>
            </div>
          </div>
        </section>
        <section className="section" id="getting-started">
          <div className="container">
            <div className="section-intro">
              <span className="eyebrow">TWO WAYS TO START</span>
              <h2>Route incoming webhooks or send your own.</h2>
              <p>
                Send events from your backend, or connect a provider when
                inbound routing is enabled. Both workflows share delivery
                history, retries, and destination management.
              </p>
            </div>
            <div className="intro-cards">
              <article>
                <span className="eyebrow">FROM A SERVICE YOU USE</span>
                <h3>Connect a source</h3>
                <p>
                  When the inbound gateway is enabled, connect a supported
                  webhook sender and route verified events to your receiving
                  applications.
                </p>
                <a className="text-link" href="/docs#inbound-routing">
                  Set up incoming webhooks →
                </a>
              </article>
              <article>
                <span className="eyebrow">FROM YOUR OWN BACKEND</span>
                <h3>Send an event</h3>
                <p>
                  Register a destination and submit an event with the API.
                  Hookstride signs each delivery and records attempts.
                </p>
                <a className="text-link" href="/docs#quickstart">
                  Send your first event →
                </a>
              </article>
            </div>
          </div>
        </section>
        <section className="section product-intro" id="about">
          <div className="container">
            <div className="section-intro">
              <span className="eyebrow">WHAT · WHY · HOW</span>
              <h2>New to Hookstride? Start here.</h2>
              <p>
                A webhook notifies another application when an event occurs.
                Hookstride handles the delivery infrastructure for commerce,
                SaaS, communication workflows, logistics, and more. Your
                services keep control of their own business logic.
              </p>
            </div>
            <div className="intro-cards">
              <article>
                <span className="eyebrow">01 / WHAT</span>
                <h3>A delivery bridge</h3>
                <p>
                  Your backend sends an event to Hookstride. We deliver a signed
                  HTTP POST to the receiving URL you configured.
                </p>
              </article>
              <article>
                <span className="eyebrow">02 / WHY</span>
                <h3>Because receivers fail</h3>
                <p>
                  Networks time out and services go offline. We store events,
                  retry transient failures, log attempts, and support replay.
                </p>
              </article>
              <article>
                <span className="eyebrow">03 / HOW</span>
                <h3>Connect, send, receive</h3>
                <p>
                  Build or choose a webhook receiver, register its URL, generate
                  an API key, and send events from your backend.
                </p>
              </article>
            </div>
            <p className="intro-more">
              <a className="text-link" href="/how-it-works">
                See the event journey and application examples →
              </a>{" "}
              <a className="text-link" href="/docs#receive-webhooks">
                Learn to build a receiving endpoint →
              </a>
            </p>
          </div>
        </section>
        <section className="section" id="use-cases">
          <div className="container">
            <div className="section-intro">
              <span className="eyebrow">BUILT FOR YOUR APPLICATIONS</span>
              <h2>One delivery layer. Many kinds of events.</h2>
              <p>
                Hookstride is not tied to payments or a particular framework. If
                your backend can send an HTTP event and another service can
                receive a signed webhook, Hookstride can handle the delivery.
              </p>
            </div>
            <div className="feature-grid">
              <article className="feature">
                <span className="feature-symbol">01 /</span>
                <h3>Messaging &amp; notifications</h3>
                <p>
                  <code>message.created</code> can notify a separate push or
                  email service after a chat message is saved.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">02 /</span>
                <h3>Bookings &amp; logistics</h3>
                <p>
                  <code>booking.confirmed</code> can notify fulfillment,
                  scheduling or delivery services.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">03 /</span>
                <h3>SaaS &amp; team workflows</h3>
                <p>
                  <code>task.updated</code> can inform integrations, audit
                  services, or automated workflows.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">04 /</span>
                <h3>Commerce &amp; fintech</h3>
                <p>
                  <code>order.paid</code> or <code>transfer.completed</code> can
                  inform downstream applications after the source verifies the
                  action.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">05 /</span>
                <h3>Identity &amp; approvals</h3>
                <p>
                  <code>verification.completed</code> can inform a business
                  application when its verification workflow reaches a decision.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">06 /</span>
                <h3>Devices &amp; operations</h3>
                <p>
                  <code>device.alert</code> can trigger an operations workflow
                  or incident notification service.
                </p>
              </article>
            </div>
            <p className="intro-more">
              <strong>When should you use Hookstride?</strong> When one
              application needs to reliably notify another about an important
              event—without building your own delivery queues, retry schedules,
              signing, and delivery logs.{" "}
              <a className="text-link" href="/how-it-works#why">
                Understand when Hookstride helps →
              </a>
            </p>
          </div>
        </section>
        <section className="section" id="features">
          <div className="container">
            <div className="section-intro">
              <span className="eyebrow">THE INFRASTRUCTURE LAYER</span>
              <h2>The webhook delivery lifecycle, managed.</h2>
              <p>
                Build the experience your users see. Keep delivery reliability
                in one place.
              </p>
            </div>
            <div className="feature-grid">
              <article className="feature">
                <span className="feature-symbol">01 /</span>
                <h3>Durable event intake</h3>
                <p>
                  Events are persisted before asynchronous delivery, with
                  idempotency keys to prevent duplicate submissions.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">02 /</span>
                <h3>Automatic retries</h3>
                <p>
                  Transient failures get retry scheduling and recovery. Inspect
                  every attempt and replay terminal events when needed.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">03 /</span>
                <h3>Signed requests</h3>
                <p>
                  HMAC signatures help your receivers verify the authenticity of
                  incoming deliveries.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">04 /</span>
                <h3>Workspace visibility</h3>
                <p>
                  Separate projects, manage API keys, monitor usage, and review
                  delivery history from one dashboard.
                </p>
              </article>
            </div>
          </div>
        </section>
        <section className="section steps-section" id="how-it-works">
          <div className="container">
            <div className="section-intro">
              <span className="eyebrow">GET STARTED</span>
              <h2>From event to endpoint.</h2>
              <p>
                Destination means a real HTTPS webhook receiver, not your
                website homepage.{" "}
                <a className="text-link" href="/docs#receive-webhooks">
                  See receiver examples →
                </a>
              </p>
            </div>
            <div className="steps-grid">
              <div>
                <span className="step-num">01</span>
                <h3>Create your workspace</h3>
                <p>Verify your email and set up a project.</p>
              </div>
              <div>
                <span className="step-num">02</span>
                <h3>Connect a destination</h3>
                <p>Add the HTTPS endpoint that receives your events.</p>
              </div>
              <div>
                <span className="step-num">03</span>
                <h3>Send an event</h3>
                <p>
                  Use the API and inspect delivery attempts in the dashboard.
                </p>
              </div>
            </div>
          </div>
        </section>
        <section className="section" id="pricing">
          <div className="container">
            <div className="section-intro">
              <span className="eyebrow">HONEST PRICING</span>
              <h2>Start free. Pay only as you grow.</h2>
              <p>
                Three prepaid plans in Ghanaian cedis. No automatic recurring
                charges or surprise overage bills.
              </p>
            </div>
            <div className="feature-grid pricing-grid">
              <article className="feature">
                <span className="eyebrow">FOR DEVELOPERS</span>
                <h3>Free</h3>
                <p className="pricing-price">GHS 0</p>
                <p>
                  1,000 accepted events each calendar month. Signed delivery,
                  retries and usage visibility.
                </p>
                <a className="text-link" href="/login">
                  Start for free →
                </a>
              </article>
              <article className="feature featured-price">
                <span className="eyebrow">FOR TEAMS</span>
                <h3>Team</h3>
                <p className="pricing-price">
                  GHS 99 <small>/ 30 days</small>
                </p>
                <p>
                  100,000 events per calendar month while your prepaid access is
                  active.
                </p>
                <a className="text-link" href="/login">
                  Get started →
                </a>
              </article>
              <article className="feature">
                <span className="eyebrow">PREPAID USAGE-BASED</span>
                <h3>Flex</h3>
                <p className="pricing-price">
                  GHS 30 <small>/ 10,000 events</small>
                </p>
                <p>
                  Pay only for accepted events. Credits roll forward until
                  consumed, with no recurring monthly payment.
                </p>
                <a className="text-link" href="/login">
                  Buy credits in your workspace →
                </a>
              </article>
            </div>
            <p className="pricing-footnote">
              Each accepted event is counted once. Automatic retries and
              idempotent duplicates are not charged again; manual replays count.
              See
              <a href="/terms">service terms</a> for refunds, billing and
              fair-use conditions.
            </p>
          </div>
        </section>
        <section className="cta-section">
          <div className="container cta-inner">
            <div>
              <span className="eyebrow">READY WHEN YOU ARE</span>
              <h2>Your webhooks deserve a better delivery path.</h2>
            </div>
            <a className="button button-light" href="/login">
              Start building <span aria-hidden="true">→</span>
            </a>
          </div>
        </section>
      </main>
    </PublicShell>
  );
}
