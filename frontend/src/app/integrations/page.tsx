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
      "Create a Shopify connection with an active destination, use your Shopify app signing secret, and register the source URL shown in the dashboard. Available where Shopify ingress is enabled.",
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
            Hookstride also supports incoming connections for Stripe, Paystack,
            GitHub, Shopify and custom HMAC senders. Configure a connection to route
            verified events by type, exact match or trusted reference to one or
            more destinations. The outgoing API works independently of incoming
            connections. Shopify uses event subscription routing where its ingress
            is enabled. Exact field matching and delivery formats depend on
            the source and destination capabilities available in your project.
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
                  When applications share a sender account, use restricted
                  reference-registration keys to bind an event reference to its
                  intended application rather than trusting user-supplied app
                  names.
                </p>
              </div>
              <div>
                <h3>Atomic outbound fan-out</h3>
                <p>
                  Send the same event to multiple destinations or give each
                  destination its own event type and payload in one submission.
                  Each recipient has its own delivery lifecycle.
                </p>
                <Link href="/docs#endpoint-post-api-v1-events-fanout">
                  Fan-out API →
                </Link>
              </div>
              <div>
                <h3>Destination-specific payload format</h3>
                <p>
                  Where delivery contracts are supported, choose a standard
                  envelope, original JSON or bounded field mapping from event
                  fields, payload fields and scalar constants. Where supported, preview a synthetic sample before saving without sending a webhook.
                </p>
                <Link href="/docs#endpoint-put-api-v1-destinations-id-delivery">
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
                <Link href="/docs#endpoint-get-api-v1-destinations-id-delivery">
                  Inspect delivery settings →
                </Link>
              </div>
            </div>
            <p>
              Current limits: arbitrary scripts, transformations that run user
              code and reproducing an upstream provider&apos;s native signature
              are not supported. The optional outbound fan-out endpoint can
              notify multiple project destinations in one atomic submission;
              each destination consumes one event allowance unit. Incoming
              routing rules and field mapping remain deliberately constrained.
              Feature availability and destination limits depend on your
              project and deployment. Shopify uses event subscriptions;
              Custom connections expose JSON conditions only when their source advertises the capability.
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
