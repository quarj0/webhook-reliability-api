import type { Metadata } from "next";
import { publicMetadata, siteDescription } from "@/lib/public-metadata";
import { PricingPlans } from "@/components/pricing-plans";
import { PublicShell } from "@/components/public-shell";
import { ProductStructuredData } from "@/components/product-structured-data";
import { AcquisitionCode } from "@/components/acquisition-code";
import { AcquisitionHome } from "@/components/acquisition-home";
import { LiveDeliveryFlow } from "@/components/live-delivery-flow";
import { SourceMarquee } from "@/components/source-marquee";
import { sendExample } from "@/lib/acquisition";

export const metadata: Metadata = publicMetadata(
  "Reliable Webhook Infrastructure",
  siteDescription,
  "/",
);

export default function HomePage() {
  return (
    <PublicShell>
      <ProductStructuredData />
      <main id="main">
        <section className="hero">
          <div className="container hero-grid">
            <div className="hero-copy">
              <span className="eyebrow">
                <span className="signal" aria-hidden="true"></span>{" "}
                BIDIRECTIONAL WEBHOOK INFRASTRUCTURE
              </span>
              <h1>
                Webhook infrastructure
                <br />
                <em>for both directions.</em>
              </h1>
              <p>
                Choose from a catalog of 100+ native incoming webhook sources or send
                signed outbound events with automatic retries and replay. Start
                with 50,000 free events every month.
              </p>
              <div className="hero-buttons">
                <a className="button button-dark" href="/login">
                  Get started for free <span aria-hidden="true">→</span>
                </a>
                <a className="button button-outline" href="/docs">
                  Explore documentation <span aria-hidden="true">↗</span>
                </a>
              </div>
              <div className="hero-points">
                <span>✓ HMAC signatures</span>
                <span>✓ Automatic retries</span>
                <span>✓ Incoming and outgoing webhooks</span>
              </div>
            </div>
            <LiveDeliveryFlow />
          </div>
        </section>

        <SourceMarquee />

        <section
          className="section acq-delivery-section"
          aria-labelledby="delivery-flow-heading"
        >
          <div className="container acq-delivery-grid">
            <div className="section-intro">
              <span className="eyebrow">QUICKSTART</span>
              <h2 id="delivery-flow-heading">
                Send your first signed event in seconds.
              </h2>
              <p>
                Submit an event over HTTPS with an idempotency key. Hookstride
                persists it, signs each delivery with HMAC-SHA256, and tracks
                every attempt automatically.
              </p>
              <a className="text-link" href="/how-it-works">
                Explore the delivery lifecycle →
              </a>
            </div>
            <AcquisitionCode
              label="Send your first event · cURL"
              code={sendExample(
                "order.paid",
                { order_id: "1042", status: "paid" },
                "order-1042-paid",
              )}
            />
          </div>
        </section>

        <section className="section" id="getting-started">
          <div className="container">
            <div className="section-intro">
              <span className="eyebrow">FROM EVENT TO DELIVERY</span>
              <h2>Connect your applications with confidence.</h2>
              <p>
                Send events from your backend or connect available providers from a
                catalog of 100+ native sources. Manage how events reach your services from
                one delivery layer, without coupling your application to
                downstream availability.
              </p>
            </div>
            <div className="intro-cards">
              <article>
                <span className="eyebrow">DELIVER TO YOUR APPLICATIONS</span>
                <h3>Connect your destinations</h3>
                <p>
                  Bring your existing HTTPS receivers and manage where your
                  events go. Each destination receives verifiable requests.
                  Where enabled, choose a{" "}
                  <a href="/integrations#payload-formats">
                    destination payload format
                  </a>
                  : an envelope, original JSON, or selected fields.
                </p>
                <a className="text-link" href="/docs#receive-webhooks">
                  Build your receiver →
                </a>
              </article>
              <article>
                <span className="eyebrow">FROM YOUR OWN BACKEND</span>
                <h3>Send an event</h3>
                <p>
                  Submit events through the API or CLI, then manage their
                  delivery independently of your application workflow.
                </p>
                <a className="text-link" href="/docs#quickstart">
                  Send your first event →
                </a>
              </article>
            </div>
            <p className="intro-more">
              <strong>100+ native incoming sources in our catalog.</strong> Verify and route
              webhooks across payments, commerce, developer tools, messaging,
              identity, and productivity, plus compatible custom HMAC senders.
              Availability depends on your project.{" "}
              <a className="text-link" href="/login">
                Sign in to browse the full catalog →
              </a>
            </p>
          </div>
        </section>
        <section className="section product-intro" id="about">
          <div className="container">
            <div className="section-intro">
              <span className="eyebrow">BUILT FOR DEVELOPERS</span>
              <h2>Infrastructure that works behind the scenes.</h2>
              <p>
                Keep event transport separate from your business logic, with a
                managed layer for moving events between independent services.
              </p>
            </div>
            <div className="intro-cards">
              <article>
                <span className="eyebrow">01 / DECOUPLE</span>
                <h3>Independent services</h3>
                <p>
                  Submit an event without waiting for another service to finish
                  processing it.
                </p>
              </article>
              <article>
                <span className="eyebrow">02 / RECOVER</span>
                <h3>Built for real-world failures</h3>
                <p>
                  Handle eligible delivery failures without maintaining your own
                  retry schedules or recovery tooling.
                </p>
              </article>
              <article>
                <span className="eyebrow">03 / CONTROL</span>
                <h3>Keep ownership of your logic</h3>
                <p>
                  Your services define and process business events. Hookstride
                  manages transport between them.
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
              <h2>One delivery layer. Many applications.</h2>
              <p>
                From customer activity to business operations, connect the
                services that need to respond to your events, regardless of your
                application framework.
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
              <article className="feature">
                <span className="feature-symbol">07 /</span>
                <h3>Data &amp; synchronization</h3>
                <p>
                  <code>record.updated</code> can notify search indexes,
                  reporting systems or data pipelines when application data
                  changes.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">08 /</span>
                <h3>Education &amp; learning</h3>
                <p>
                  <code>course.completed</code> can notify certificate services,
                  learning records or student portals when a learner completes a
                  course.
                </p>
              </article>
            </div>
          </div>
        </section>
        <section className="section" id="features">
          <div className="container">
            <div className="section-intro">
              <span className="eyebrow">THE INFRASTRUCTURE LAYER</span>
              <h2>Engineered for dependable delivery.</h2>
              <p>
                A managed foundation for secure event intake, distribution and
                recovery across your applications.
              </p>
            </div>
            <div className="feature-grid">
              <article className="feature">
                <span className="feature-symbol">01 /</span>
                <h3>Durable event processing</h3>
                <p>
                  Events are persisted before asynchronous delivery, with
                  idempotency keys to prevent duplicate submissions.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">02 /</span>
                <h3>Delivery resilience</h3>
                <p>
                  Recover from eligible network and destination failures, with
                  independent delivery attempts and replay when needed.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">03 /</span>
                <h3>Secure communication</h3>
                <p>
                  Verify supported incoming signatures and deliver
                  authenticated webhook requests to your receivers.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">04 /</span>
                <h3>Operational visibility</h3>
                <p>
                  Manage projects, access, usage and delivery health from one
                  workspace.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">05 /</span>
                <h3>Event routing and distribution</h3>
                <p>
                  Route verified incoming events by configured rules or send
                  application events to multiple destinations with fan-out.
                </p>
              </article>
              <article className="feature">
                <span className="feature-symbol">06 /</span>
                <h3>Developer-first integration</h3>
                <p>
                  Work with the API, CLI and dashboard to connect and manage
                  your services using the tools that fit your workflow.
                </p>
              </article>
            </div>
          </div>
        </section>
        <section className="section steps-section" id="how-it-works">
          <div className="container">
            <div className="section-intro">
              <span className="eyebrow">GET STARTED</span>
              <h2>From event to endpoint, in three steps.</h2>
              <p>
                Connect your services with a simple API or CLI workflow.{" "}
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
        <AcquisitionHome />
        <PricingPlans />
        <section className="cta-section">
          <div className="container cta-inner">
            <div>
              <span className="eyebrow">READY WHEN YOU ARE</span>
              <h2>Build what matters. Leave delivery to us.</h2>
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
