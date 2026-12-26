import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";

import { PublicShell } from "@/components/public-shell";
import "./integrations.css";

export const metadata: Metadata = publicMetadata(
  "Webhook Integrations and Event Routing",
  "Verify incoming webhooks, route matching events, and choose signed destination payload formats such as original JSON or field mapping where available.",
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
          <h1>Webhook integrations and event routing</h1>
          <p className="integration-lead">
            Send a webhook to one or more destinations from your backend.
            Each destination has its own delivery status, attempts, and retries.
          </p>
          <p className="integration-lead">
            Hookstride also supports incoming connections for Stripe, Paystack,
            GitHub and custom HMAC senders. Configure a connection to route
            verified events to one or more destinations using the routing options
            supported by that source. The outgoing API works independently of incoming
            connections. Check your project’s Connections page for Shopify
            availability.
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
              These are the incoming signature formats Hookstride can verify
              directly through its incoming gateway. Applications using other
              providers can still send verified events through the outgoing API.
            </p>
            <ul className="production-provider-grid" aria-label="Webhook providers">
              {providers.map((provider) => {
                const slug = provider.name.toLowerCase().replaceAll(" ", "-");
                return (
                  <li key={provider.name}>
                    <article className="production-provider-card" aria-label={provider.name}>
                      <div className="production-provider-title">
                        {provider.name !== "Custom HMAC" ? (
                          // eslint-disable-next-line @next/next/no-img-element
                          <img src={"/provider-logos/" + slug + ".svg"} alt="" width={40} height={40} loading="lazy" />
                        ) : <span aria-hidden="true" className="production-provider-glyph">{"{ }"}</span>}
                        <h3>{provider.name}</h3>
                      </div>
                      <p><strong>{provider.verification}</strong></p>
                      <p>{provider.guidance}</p>
                      <Link href="/docs#provider-credentials">Setup and credential guide →</Link>
                    </article>
                  </li>
                );
              })}
            </ul>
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
                <h3>Advanced routing conditions</h3>
                <p>
                  Flex and Team can combine typed JSON equality and field-presence
                  checks for eligible sources. Route paid orders to fulfillment
                  while keeping other events on a separate path.
                </p>
                <Link href="/docs#advanced-routing">Advanced routing guide →</Link>
              </div>
              <div>
                <h3>Trusted reference routing</h3>
                <p>
                  When applications share a sender account, use restricted
                  reference-registration keys to bind an event reference to its
                  intended application rather than trusting user-supplied app
                  names.
                </p>
              </div>
              <div>
                <h3>Atomic outbound fan-out</h3>
                <p>
                  When fan-out is available for your project, submit one event
                  for several destinations, or set a different event type and
                  payload for each. Hookstride tracks each delivery separately.
                </p>
                <Link href="/docs/reference#endpoint-post-api-v1-events-fanout">
                  Fan-out API →
                </Link>
              </div>
              <div>
                <h3 id="payload-formats">Payload formats and transformations</h3>
                <p>
                  Where delivery formats are enabled, choose a standard envelope,
                  original JSON, or a field map for each destination. A field map
                  lets you select and rename JSON fields or add fixed values.{" "}
                  <Link href="/docs#destination-payload-format">See the supported formats and setup.</Link>
                </p>
                <p>
                  Original JSON preserves the event data, not the original
                  request bytes. Hookstride signs each delivered body with the
                  destination’s own signing secret.
                </p>
              </div>
              <div>
                <h3>Destination authentication</h3>
                <p>
                  Supported destinations can include a bearer token or API key
                  when the receiver requires it. Hookstride still signs
                  each outgoing delivery.
                </p>
                <Link href="/docs/reference#endpoint-get-api-v1-destinations-id-delivery">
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
              <Link href="/use-cases/incoming-webhooks">Incoming webhook guide →</Link>
              <Link href="/docs#delivery-recovery">Delivery troubleshooting →</Link>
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
