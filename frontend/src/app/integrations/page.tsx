import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";

import { PublicShell } from "@/components/public-shell";
import "./integrations.css";

export const metadata: Metadata = publicMetadata(
  "Webhook routing and integrations",
  "Connect your applications and supported webhook providers through one event routing and delivery layer, with flexible destination rules and fan-out.",
  "/integrations",
);

const providers = [
  {
    name: "Stripe",
    verification: "Endpoint signing secret",
    guidance:
      "Register the Hookstride source URL with Stripe, select its events, then save the endpoint's whsec_ secret.",
  },
  {
    name: "GitHub",
    verification: "Webhook secret",
    guidance:
      "Register the source URL as a GitHub webhook and use the secret configured for that webhook.",
  },
  {
    name: "Paystack",
    verification: "Webhook signing secret (or legacy API key)",
    guidance:
      "Prefer the endpoint's whsec_ signing secret for timestamped Paystack webhooks. Legacy X-Paystack-Signature endpoints use a full-access sk_ API key; assess the credential risk before using that compatibility mode.",
  },
  {
    name: "Shopify",
    verification: "App signing secret · HMAC-SHA256 (Base64)",
    guidance:
      "Check for Shopify in your project’s Connections. If available, choose an active destination, enter your Shopify app signing secret, and register the webhook URL Hookstride gives you in Shopify.",
  },
  {
    name: "Custom HMAC",
    verification: "Timestamped HMAC-SHA256",
    guidance:
      "Connect your own application or a compatible sender using the Hookstride signing secret and documented HMAC protocol.",
  },
] as const;

export default function IntegrationsPage() {
  return (
    <PublicShell>
      <main id="main" className="integration-guide">
        <div className="container integration-guide-inner">
          <span className="eyebrow">INTEGRATIONS &amp; ROUTING</span>
          <h1>Connect the systems you use.</h1>
          <p className="integration-lead">
            Connect your backend to one or more services through a single
            delivery API. Each destination has its own delivery lifecycle,
            so your application can keep its integrations independent.
          </p>
          <p className="integration-lead">
            Hookstride supports incoming connections for Stripe, Paystack,
            GitHub, compatible custom HMAC senders, and Shopify where setup is
            available. Configure a connection to route
            verified events by type, exact match or trusted reference to one or
            more destinations. The outgoing API works independently of incoming
            connections. Check your project’s Connections page for Shopify
            availability. Exact field matching and delivery formats depend on
            the source and destination.
          </p>
          <div
            className="integration-choices"
            aria-label="Choose your workflow"
          >
            <article>
              <span className="eyebrow">OUTBOUND API</span>
              <h2>Send an event</h2>
              <p>
                Submit an authenticated event for a configured destination.
                Hookstride signs delivery, records attempts and retries eligible
                failures. No incoming gateway is required.
              </p>
              <Link href="/docs#quickstart">Send your first event →</Link>
            </article>
            <article>
              <span className="eyebrow">INCOMING WEBHOOK ROUTING</span>
              <h2>Route a provider&apos;s webhooks</h2>
              <p>
                Configure a supported sender to verify and route its events by
                type or trusted reference. Multiple matching routes can forward
                to different applications.
              </p>
              <Link href="/docs#inbound-routing">
                Configure incoming routing →
              </Link>
            </article>
          </div>

          <section
            className="integration-section"
            aria-labelledby="providers-title"
          >
            <h2 id="providers-title">Incoming signature verification</h2>
            <p>
              These are examples of incoming signature formats in Hookstride’s
              native source catalog, which includes more than 100 entries.
              Check your project’s Connections page for enabled providers.
              Applications using other providers can still send verified events
              through the outgoing API.
            </p>
            <p><Link className="text-link" href="/login">Sign in to explore the native source catalog →</Link></p>
            <div className="integration-table-scroll">
              <table>
                <thead>
                  <tr>
                    <th scope="col">Sender</th>
                    <th scope="col">Verification</th>
                    <th scope="col">How to connect</th>
                  </tr>
                </thead>
                <tbody>
                  {providers.map((provider) => (
                    <tr key={provider.name}>
                      <th scope="row">{provider.name}</th>
                      <td>{provider.verification}</td>
                      <td>{provider.guidance}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p>
              Connect your own applications and services using Custom HMAC.
              Securely receive, verify and route events from your backends,
              internal systems, IoT devices and compatible external senders
              using Hookstride&apos;s signing protocol. For third-party providers
              that use a different, unsupported signature format, verify their
              events in your application before forwarding them through the
              outgoing API.
            </p>
          </section>

          <section
            className="integration-section"
            aria-labelledby="routing-title"
          >
            <h2 id="routing-title">Routing and delivery formats</h2>
            <div className="integration-feature-list">
              <div>
                <h3>Event-type routing</h3>
                <p>
                  Route <code>order.*</code> to one application and{" "}
                  <code>customer.updated</code> to another. Multiple matching
                  rules can deliver to several destinations, subject to the
                  configured fan-out limit.
                </p>
              </div>
              <div>
                <h3>JSON-field filtering</h3>
                <p>
                  For sources supporting field selectors, combine an event
                  pattern with an exact JSON field value, such as
                  <code> data.status = paid</code>. Event-only sources do not
                  accept field selectors.
                </p>
              </div>
              <div>
                <h3>Advanced routing conditions</h3>
                <p>Eligible rule-based sources can combine typed JSON equality and field-presence checks. Availability depends on the source; unsupported connections retain their existing routing options.</p>
                <Link href="/docs#advanced-routing">Advanced routing guide →</Link>
              </div>
              <div>
                <h3>Trusted reference routing</h3>
                <p>
                  Existing reference-mode integrations may use restricted
                  registration keys; they are not supported by Go-managed event-rule
                  sources. Use the scoped control API for configuration.
                </p>
              </div>
              <div>
                <h3>Atomic outbound fan-out</h3>
                <p>
                  Send the same event to multiple destinations or give each
                  destination its own event type and payload in one submission.
                  Each recipient has its own delivery lifecycle.
                </p>
                <Link href="/docs#endpoint-post-api-v2-events-fanout">
                  Fan-out API →
                </Link>
              </div>
              <div>
                <h3 id="payload-formats">Payload formats and transformations</h3>
                <p>
                  Where delivery formats are enabled, choose a standard envelope,
                  original JSON, or a field map for each destination. A field map
                  lets you select and rename JSON fields or add fixed values.{" "}
                  <Link href="/docs#payload-transformation">See the supported formats and setup.</Link>
                </p>
                <p>
                  Original JSON preserves the event data, not the original request bytes.
                  Hookstride signs each delivered body with the destination’s own signing secret.
                  Where supported, preview a synthetic sample before saving without sending a webhook.
                </p>
                <Link href="/docs#endpoint-post-control-v2-projects-project-id-destinations-destination-id-delivery">
                  Delivery formats →
                </Link>
              </div>
              <div>
                <h3>Destination authentication</h3>
                <p>
                  Supported delivery contracts can add a Bearer token or
                  X-Api-Key for receivers that require authentication. Every
                  delivery still carries an independent Hookstride HMAC signature.
                </p>
                <Link href="/docs#endpoint-get-control-v2-projects-project-id-destinations-destination-id-delivery">
                  Inspect delivery settings →
                </Link>
              </div>
            </div>
            <p>
              Field maps use JSON fields and fixed values rather than scripts.
              Hookstride&apos;s outgoing signature is separate from the upstream
              provider&apos;s signature. The optional outbound fan-out endpoint can
              notify multiple project destinations in one atomic submission;
              each destination counts as one event.
              Your project determines which features and destination limits
              apply. If Shopify is available, it uses event subscriptions.
              JSON conditions are available on supported Custom connections.
            </p>
          </section>

          <section
            className="integration-section integration-next"
            aria-labelledby="integration-help"
          >
            <h2 id="integration-help">Test with your application</h2>
            <p>
              Start with a receiver you control, verify signatures and record
              event IDs so retries remain safe.
            </p>
            <div className="integration-links">
              <Link href="/docs#receive-webhooks">Receiver examples →</Link>
              <Link href="/docs#provider-credentials">Credential setup →</Link>
              <a href="https://status.hookstride.com/">
                Check service status →
              </a>
              <Link href="/support">Request an integration →</Link>
            </div>
          </section>
        </div>
      </main>
    </PublicShell>
  );
}
