import type { Metadata } from "next";
import { PublicShell } from "@/components/public-shell";
export const metadata: Metadata = {
  title: "How Hookstride works",
  description:
    "Learn how Hookstride accepts, signs, retries, and tracks webhook deliveries between your applications.",
  alternates: { canonical: "/how-it-works" },
};
export default function HowPage() {
  return (
    <PublicShell>
      <main id="main">
        <section className="page-hero explainer-hero">
          <div className="container narrow">
            <span className="eyebrow">A PLAIN-ENGLISH INTRODUCTION</span>
            <h1>
              What is Hookstride?
              <br />
              Why use it? How does it work?
            </h1>
            <p>
              Hookstride is the delivery layer between an event in your backend
              and the service that needs to know about it. Learn the moving
              parts before writing code.
            </p>
            <div className="hero-buttons">
              <a className="button button-dark" href="/docs#quickstart">
                Start the technical guide <span aria-hidden="true">→</span>
              </a>
              <a className="button button-outline" href="/login">
                Create a workspace
              </a>
            </div>
          </div>
        </section>
        <div className="container explainer-body">
          <nav
            className="explainer-jump"
            aria-label="How Hookstride works sections"
          >
            <a href="#what">What it is</a>
            <a href="#why">Why it matters</a>
            <a href="#use-cases">Use cases</a>
            <a href="#flow">The event journey</a>
            <a href="#realtime">When to use Hookstride</a>
            <a href="#responsibilities">What you build</a>
            <a href="#credentials">Where keys go</a>
            <a href="#setup">Get started</a>
            <a href="#questions">Common questions</a>
          </nav>
          <section className="explainer-section" id="what">
            <span className="eyebrow">01 / UNDERSTAND THE PRODUCT</span>
            <h2>
              Webhooks connect applications. Hookstride makes delivery reliable.
            </h2>
            <p>
              A <strong>webhook</strong> is an HTTP request one system sends to
              another when something happens. For example, a collaboration app
              can notify an automation service after a task changes, while a
              messaging app can notify a separate push-notification service
              after saving a message.
            </p>
            <p>
              Without a delivery layer, the app must manage failures, timeouts,
              retry schedules, signatures, and delivery logs.{" "}
              <strong>
                Hookstride accepts your event, stores it, and delivers a signed
                HTTP POST to your chosen receiving URL.
              </strong>{" "}
              It tracks attempts and retries transient failures.
            </p>
            <div
              className="explainer-flow"
              role="img"
              aria-label="Your backend sends an event to Hookstride, which delivers it to your receiving application"
            >
              <div>
                <small>EVENT SOURCE</small>
                <strong>Your backend</strong>
                <span>Task updated</span>
              </div>
              <b aria-hidden="true">→</b>
              <div className="flow-focus">
                <small>DELIVERY INFRASTRUCTURE</small>
                <strong>Hookstride</strong>
                <span>Queue · Sign · Retry · Track</span>
              </div>
              <b aria-hidden="true">→</b>
              <div>
                <small>DESTINATION</small>
                <strong>Receiver URL</strong>
                <span>Process the event</span>
              </div>
            </div>
            <p className="explainer-note">
              Hookstride is <strong>not</strong> a payment processor, event
              scheduler, email provider, or replacement for your application's
              business logic.
            </p>
          </section>
          <section className="explainer-section" id="why">
            <span className="eyebrow">02 / WHY DEVELOPERS USE IT</span>
            <h2>What if the destination is down?</h2>
            <p>
              Imagine a task-management application updates an assigned task.
              Its backend sends <code>task.updated</code> through Hookstride to
              an automation service, but the receiver returns{" "}
              <code>503 Service Unavailable</code>. Without a delivery layer,
              the notification could be lost unless you build your own queue,
              retries, and monitoring.
            </p>
            <div className="explainer-cards">
              <article>
                <span className="eyebrow">WITHOUT HOOKSTRIDE</span>
                <h3>Build every delivery concern</h3>
                <p>
                  Persist events, schedule retries, handle duplicate sends,
                  secure each request, and troubleshoot errors across services.
                </p>
              </article>
              <article>
                <span className="eyebrow">WITH HOOKSTRIDE</span>
                <h3>Focus on the business event</h3>
                <p>
                  Send one authenticated API request. Inspect delivery history;
                  Hookstride retries supported transient failures and signs each
                  delivery.
                </p>
              </article>
            </div>
            <p>
              Delivery is <strong>at least once</strong>, not exactly once. Your
              receiver must safely handle the same event more than once, and an
              accepted event does not guarantee immediate downstream processing.
            </p>
          </section>
          <section className="explainer-section" id="use-cases">
            <span className="eyebrow">03 / USE CASES</span>
            <h2>
              Hookstride works wherever applications need to react to events.
            </h2>
            <div className="explainer-cards">
              <article>
                <span className="eyebrow">COMMUNICATION WORKFLOWS</span>
                <h3>Chat notification triggers</h3>
                <p>
                  After a messaging app saves a message,{" "}
                  <code>message.created</code> can trigger a separate email or
                  push notification backend. Hookstride does not send the
                  message or push itself.
                </p>
              </article>
              <article>
                <span className="eyebrow">BOOKINGS &amp; LOGISTICS</span>
                <h3>Confirmed bookings</h3>
                <p>
                  <code>booking.confirmed</code> can notify scheduling, CRM or
                  operations services when a reservation changes state.
                </p>
              </article>
              <article>
                <span className="eyebrow">SAAS &amp; COLLABORATION</span>
                <h3>Workflow updates</h3>
                <p>
                  <code>task.updated</code> can inform another application's
                  audit trail, integration or automation worker.
                </p>
              </article>
              <article>
                <span className="eyebrow">COMMERCE, IDENTITY &amp; IOT</span>
                <h3>Business and device events</h3>
                <p>
                  <code>order.paid</code>, <code>verification.completed</code>,
                  and <code>device.alert</code> can reach their intended
                  services using the same delivery API.
                </p>
              </article>
            </div>
            <p>
              These are examples of <strong>custom event types</strong> your
              application defines and submits. Hookstride does not automatically
              detect payments, save chat messages, monitor devices, or execute
              business workflows for you.
            </p>
          </section>
          <section className="explainer-section" id="flow">
            <span className="eyebrow">04 / FOLLOW ONE EVENT</span>
            <h2>A task update, step by step</h2>
            <ol className="explainer-list">
              <li>
                <strong>The collaboration app updates a task.</strong> Its
                backend commits task <code>T-104</code> with its new status.
              </li>
              <li>
                <strong>The app sends an event.</strong> It submits{" "}
                <code>task.updated</code> to <code>POST /api/v1/events/</code>,
                using its Hookstride project API key and the destination UUID of
                an automation service.
              </li>
              <li>
                <strong>Hookstride accepts the event.</strong> It persists the
                event, checks the project's quota, and queues a delivery.
              </li>
              <li>
                <strong>Hookstride calls the destination.</strong> It sends
                signed JSON to the HTTPS URL the developer registered.
              </li>
              <li>
                <strong>The receiver checks and processes it.</strong> It
                verifies the signature and timestamp, prevents duplicate
                processing, safely records work, and returns HTTP 2xx.
              </li>
              <li>
                <strong>Hookstride records the result.</strong> Failed transient
                attempts are retried according to policy. The developer can
                inspect status and attempts, or replay a terminal event.
              </li>
            </ol>
          </section>
          <section className="explainer-section" id="realtime">
            <span className="eyebrow">05 / WHEN TO USE HOOKSTRIDE</span>
            <h2>
              Choose Hookstride when your services need dependable event
              delivery.
            </h2>
            <p>
              Use Hookstride after a business action has been confirmed and
              another backend needs to respond. It makes delivery observable and
              recoverable even when the destination temporarily fails.
            </p>
            <div className="explainer-cards">
              <article>
                <span className="eyebrow">WHEN AN EVENT MATTERS</span>
                <h3>Keep dependent services informed</h3>
                <p>
                  Forward <code>booking.confirmed</code>,{" "}
                  <code>task.updated</code> or{" "}
                  <code>verification.completed</code> to the service responsible
                  for the next action.
                </p>
              </article>
              <article>
                <span className="eyebrow">WHEN DELIVERY CAN FAIL</span>
                <h3>Retry without rebuilding infrastructure</h3>
                <p>
                  Hookstride queues events, signs requests, retries supported
                  failures, and records delivery attempts for troubleshooting.
                </p>
              </article>
            </div>
            <p>
              <strong>What you still own:</strong> your application decides when
              an event happens, and the receiving service verifies and processes
              it. Delivery is asynchronous and at least once; receivers must
              support duplicates.
            </p>
          </section>
          <section className="explainer-section" id="responsibilities">
            <span className="eyebrow">06 / WHO DOES WHAT?</span>
            <h2>You define the event and receiver. We handle transport.</h2>
            <div className="explainer-table-wrap">
              <table className="explainer-table">
                <thead>
                  <tr>
                    <th>Task</th>
                    <th>Your application</th>
                    <th>Hookstride</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>
                      Decide when a booking, message, or workflow event happened
                    </td>
                    <td>Yes</td>
                    <td>No</td>
                  </tr>
                  <tr>
                    <td>Send the event using a project API key</td>
                    <td>Yes</td>
                    <td>Accept it</td>
                  </tr>
                  <tr>
                    <td>Provide an HTTPS receiving endpoint</td>
                    <td>Yes, or use an existing receiver</td>
                    <td>Store the destination URL</td>
                  </tr>
                  <tr>
                    <td>Sign, queue, and retry webhook delivery</td>
                    <td>No</td>
                    <td>Yes</td>
                  </tr>
                  <tr>
                    <td>Verify signatures and deduplicate at the receiver</td>
                    <td>Yes</td>
                    <td>Provide signed headers</td>
                  </tr>
                  <tr>
                    <td>Run application-specific business logic</td>
                    <td>Yes</td>
                    <td>No</td>
                  </tr>
                  <tr>
                    <td>Track delivery attempts and manual replay</td>
                    <td>Use dashboard/API</td>
                    <td>Yes</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="explainer-note">
              A destination is <strong>not</strong> your homepage. A task
              application might implement{" "}
              <code>https://api.tasks.example/webhooks/hookstride/</code>. That
              illustrative receiving endpoint must be created by the application
              owner; Hookstride does not create it automatically.
            </p>
          </section>

          <section className="explainer-section" id="credentials">
            <span className="eyebrow">07 / OPTIONAL PROVIDER CREDENTIALS</span>
            <h2>
              Integrating payments or identity providers? Keep the keys
              separate.
            </h2>
            <p>
              Provider integrations are optional; you can send booking,
              messaging, logistics, or SaaS events without connecting Stripe,
              Paystack, PayPal, or Didit. <strong>API credentials</strong> let
              your application call a provider.{" "}
              <strong>Webhook signing credentials</strong> let a receiver verify
              an incoming notification. <strong>Hookstride project keys</strong>{" "}
              let your backend send events to Hookstride. These are different
              credentials and are not interchangeable.
            </p>
            <div className="explainer-table-wrap">
              <table className="explainer-table">
                <thead>
                  <tr>
                    <th>Credential</th>
                    <th>Where to store or configure it</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>
                      Stripe publishable key <code>pk_...</code>
                    </td>
                    <td>
                      Your checkout frontend, if using Stripe client-side SDKs
                    </td>
                  </tr>
                  <tr>
                    <td>
                      Stripe secret API key <code>sk_...</code>
                    </td>
                    <td>
                      Your application's server environment or secret manager,
                      never Hookstride's outgoing API
                    </td>
                  </tr>
                  <tr>
                    <td>
                      Stripe webhook signing secret <code>whsec_...</code>
                    </td>
                    <td>
                      Hookstride{" "}
                      <strong>
                        Connections → Incoming sources → Stripe → Signing secret
                      </strong>
                      , only when the inbound gateway is enabled; otherwise your
                      own Stripe webhook receiver
                    </td>
                  </tr>
                  <tr>
                    <td>
                      Paystack public key <code>pk_...</code>
                    </td>
                    <td>Your application's checkout frontend</td>
                  </tr>
                  <tr>
                    <td>
                      Paystack secret key <code>sk_...</code>
                    </td>
                    <td>
                      Your application's server. Paystack also uses this{" "}
                      <em>full-access API key</em> to sign webhooks, so
                      Hookstride's optional Paystack source would need it to
                      verify events. Treat that as a high-trust integration.
                    </td>
                  </tr>
                  <tr>
                    <td>PayPal client ID and client secret</td>
                    <td>
                      Your application's PayPal integration; Hookstride does not
                      currently implement native PayPal webhook verification
                    </td>
                  </tr>
                  <tr>
                    <td>Didit API key and webhook signing secret</td>
                    <td>
                      Keep the API key in your own backend; use the separate
                      signing secret in a compatible verified receiver.
                      Hookstride does not currently implement native Didit
                      webhook verification
                    </td>
                  </tr>
                  <tr>
                    <td>Hookstride project API key</td>
                    <td>
                      Your sending backend environment; create in{" "}
                      <strong>Dashboard → API keys</strong>
                    </td>
                  </tr>
                  <tr>
                    <td>Hookstride destination signing secret</td>
                    <td>
                      Your receiving backend environment; supplied once when
                      creating a destination in Hookstride
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="explainer-note">
              <strong>Two different paths:</strong> For the standard outgoing
              API, your provider keys remain in your application. If the{" "}
              <strong>optional inbound gateway</strong> is enabled, create an
              incoming source in Hookstride, copy its generated URL into the
              provider's webhook settings, and enter the provider's correct
              webhook verification credential in Hookstride. The gateway
              currently supports Stripe, Paystack, GitHub and custom HMAC
              sources—not PayPal or Didit. Do not enable it in production
              without completing its security and network-egress review.
            </p>
            <p>
              <a className="text-link" href="/docs#provider-credentials">
                See the credential table, source setup and environment-variable
                examples →
              </a>
            </p>
          </section>

          <section className="explainer-section" id="setup">
            <span className="eyebrow">08 / CONNECT YOUR APPLICATION</span>
            <h2>From dashboard to your first delivery</h2>
            <ol className="explainer-list">
              <li>
                <strong>Build or choose a receiver.</strong> Create an HTTP POST
                route in Django, FastAPI, Express, Laravel, or use a supported
                external webhook listener. Respond with 2xx only when the event
                is safely accepted.
              </li>
              <li>
                <strong>Register its public URL.</strong> Open the Hookstride
                dashboard, add a destination, and save its one-time signing
                secret for signature verification.
              </li>
              <li>
                <strong>Generate a project API key.</strong> Store it in your
                backend's environment, not browser JavaScript, mobile apps, or
                source control.
              </li>
              <li>
                <strong>Send an event from your backend.</strong> Call{" "}
                <code>POST /api/v1/events/</code> with the destination UUID,
                event type, payload, and a stable <code>Idempotency-Key</code>.
              </li>
              <li>
                <strong>Test a failure.</strong> Inspect the delivery status and
                attempts, then confirm retries and deduplication at your
                receiver.
              </li>
            </ol>
            <div className="explainer-actions">
              <a className="button button-dark" href="/docs#send-events">
                See sending examples →
              </a>
              <a
                className="button button-outline"
                href="/docs#receive-webhooks"
              >
                Build a receiver →
              </a>
            </div>
          </section>
          <section className="explainer-section" id="questions">
            <span className="eyebrow">09 / COMMON QUESTIONS</span>
            <h2>Questions developers ask first</h2>
            <div className="explainer-faq">
              <details>
                <summary>
                  Can Hookstride deliver notification events from a chat app?
                </summary>
                <p>
                  Yes. After the chat server stores a message, it can send{" "}
                  <code>message.created</code> to Hookstride to notify a
                  separate notifications backend. The receiving notification
                  backend decides how to contact the user. Hookstride delivers
                  the event; it does not send SMS, email, or push notifications
                  directly.
                </p>
              </details>
              <details>
                <summary>Do I need to build an entire webhook system?</summary>
                <p>
                  No. You implement your business event and a receiver (or use a
                  receiver that already exists). Hookstride provides the
                  queueing, signed delivery, retries, logging, and replay
                  infrastructure.
                </p>
              </details>
              <details>
                <summary>
                  Can I put my website's homepage as the destination?
                </summary>
                <p>
                  Usually not. The destination needs to accept POST requests,
                  verify Hookstride's signature, record and process events, and
                  respond with 2xx. A normal homepage typically does none of
                  those.
                </p>
              </details>
              <details>
                <summary>Do recipients need a Hookstride account?</summary>
                <p>
                  No. Only the sending project needs Hookstride credentials. A
                  receiving service only needs the signed request format and the
                  destination's signing secret.
                </p>
              </details>
              <details>
                <summary>Can I start without creating a receiver?</summary>
                <p>
                  Yes. Register a temporary webhook testing service URL and send
                  a sample event. Replace it with your production HTTPS endpoint
                  before handling real events; never send sensitive user data to
                  public testing URLs.
                </p>
              </details>
              <details>
                <summary>
                  Can I send one event to multiple destinations?
                </summary>
                <p>
                  The standard outgoing API targets one destination UUID per
                  event. Create an event for each destination you want to
                  notify. An optional inbound gateway supports routing a
                  verified upstream webhook to one or more destinations, but
                  that gateway is disabled by default.
                </p>
              </details>
              <details>
                <summary>
                  Should I paste my Stripe or Paystack secret API key into
                  Hookstride?
                </summary>
                <p>
                  Not to send your own events. Your checkout API credentials
                  belong on your backend. The optional Stripe incoming
                  connection needs its endpoint signing secret—not its API key.
                  Paystack is different: its webhook HMAC uses the full-access
                  Paystack secret API key, so only configure that connection
                  after reviewing the security implications.
                </p>
              </details>
              <details>
                <summary>
                  Does Hookstride receive external provider webhooks too?
                </summary>
                <p>
                  Yes, where the optional inbound gateway is enabled. Configure
                  an incoming source, the provider's signing secret, and a route
                  to an active destination. The core events API remains
                  available without incoming connections. The gateway supports
                  Stripe, Paystack, GitHub, and custom HMAC senders; other
                  providers need their own verified receiver or adapter.
                </p>
              </details>
            </div>
          </section>
        </div>
        <section className="cta-section">
          <div className="container cta-inner">
            <div>
              <span className="eyebrow">READY TO BUILD</span>
              <h2>Understand the flow. Then ship your first event.</h2>
            </div>
            <a className="button button-light" href="/docs#quickstart">
              Read the integration guide →
            </a>
          </div>
        </section>
      </main>
    </PublicShell>
  );
}
