import { DocsCopyGlyph } from "@/components/docs-copy-glyph";
import type { Metadata } from "next";
import { ArrowRight, ExternalLink, ShieldCheck } from "lucide-react";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";
import { DocsShell } from "@/components/docs-shell";
import { DocsWorkbench } from "@/components/docs-workbench";
import { DocsFooter } from "@/components/docs-footer";
import { ReferenceContent } from "@/components/docs-reference-content";
import { docsApiBaseUrl } from "@/lib/docs-api-base";
import { djangoDocsExamples } from "@/data/django-docs-examples";
import { languageSdkExamples, languageSdkSetup } from "@/data/language-sdk-examples";

export const metadata: Metadata = publicMetadata(
  "Developer documentation",
  "Hookstride documentation for signed webhook event delivery, retries, security and project setup.",
  "/docs",
);

const receiver = `curl -X POST 'https://api.example.com/control/v2/projects/PROJECT_UUID/destinations/' \\
  -H "Authorization: Bearer $HOOKSTRIDE_CONTROL_TOKEN" \\
  -H "Content-Type: application/json" \\
  -d '{"name":"Task notifications","url":"https://your-app.example.com/webhooks/hookstride"}'`;
function productionExample(
  id: keyof typeof djangoDocsExamples,
  baseUrl: string,
) {
  return djangoDocsExamples[id].replaceAll("__HOOKSTRIDE_BASE_URL__", baseUrl);
}

function CodeBlock({ id, children }: { id: string; children: string }) {
  return (
    <pre className="guide-code" tabIndex={0} aria-label="Code example">
      <code id={id}>{children}</code>
    </pre>
  );
}
function SdkCopyButton({ target, label }: { target: string; label: string }) {
  return (
    <button type="button" className="mini-copy docs-copy-icon" data-copy-target={target} aria-label={label}><DocsCopyGlyph /></button>
  );
}
function SectionHead({
  kicker,
  title,
  children,
}: {
  kicker: string;
  title: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="section-heading">
      <div>
        <span className="section-overline">{kicker}</span>
        <h2>{title}</h2>
        {children && <p>{children}</p>}
      </div>
    </div>
  );
}
const API_SCOPES = [
  ["events:write", "Send webhook events"],
  ["events:read", "Read events and delivery history"],
  ["events:replay", "Replay failed or historical events"],
  ["destinations:read", "View destinations"],
  ["destinations:write", "Create and update destinations"],
  ["sources:read", "View inbound sources"],
  ["sources:write", "Create and update inbound sources"],
  ["routes:read", "View routing rules"],
  ["routes:write", "Manage routing rules and bindings"],
  ["metrics:read", "View delivery and intake metrics"],
  ["alerts:read", "View alerts"],
  ["alerts:write", "Manage alerts"],
  ["usage:read", "View project and quota usage"],
] as const;

export default async function DocsPage() {
  const baseUrl = await docsApiBaseUrl();
  return (
    <DocsShell reference>
      <main id="main" className="max-w-5xl space-y-16">
        <section id="overview" className="space-y-6 scroll-mt-24">
          <div className="inline-flex items-center gap-2 rounded-full border border-indigo-500/25 bg-orange-500/10 px-3 py-1 font-mono text-[11px] text-orange-300">
            Developer Documentation
          </div>
          <h1 className="text-4xl font-bold tracking-tight text-zinc-50 sm:text-5xl">
            Every event. <span className="text-orange-400">Accounted for.</span>
          </h1>
          <p className="max-w-2xl text-sm leading-relaxed text-zinc-400 sm:text-base">
            Send events or verify incoming webhooks from supported sources. Hookstride persists accepted events, signs outgoing requests with HMAC-SHA256, retries eligible failures, and records every attempt. Receivers must handle duplicates.
          </p>
          <div className="flex flex-wrap items-center gap-3">
            <Link
              href="/login?signup=1"
              className="inline-flex items-center gap-1.5 rounded-lg bg-orange-500 px-4 py-2 text-xs font-medium text-white hover:bg-orange-400"
            >
              Create free account <ArrowRight className="h-3.5 w-3.5" />
            </Link>
            <Link
              href="/docs/reference"
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-800 bg-[#111113] px-4 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-900"
            >
              API Reference <ExternalLink className="h-3.5 w-3.5 text-zinc-400" />
            </Link>
          </div>
          <div className="inline-flex flex-wrap items-center gap-3 rounded-xl border border-zinc-800 bg-[#111113] px-4 py-2.5">
            <span className="font-mono text-[10px] uppercase text-zinc-500">Base URL</span>
            <code id="base-url" className="font-mono text-xs text-emerald-300">{baseUrl}</code>
          </div>
        </section>

        <DocsWorkbench baseUrl={baseUrl} />

        {/* Concepts */}
        <section id="concepts" className="space-y-4 scroll-mt-24">
          <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
            What is Hookstride?
          </h2>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            {[
              ["Your backend", "Commits state and submits the event with an Idempotency-Key."],
              ["Hookstride", "Persists durably, signs with HMAC-SHA256, retries, and logs attempts."],
              ["Receiver", "Verifies the raw body signature and handles duplicates safely."],
            ].map(([title, desc]) => (
              <div key={title} className="rounded-xl border border-zinc-800/90 bg-[#111113] p-4">
                <h3 className="text-sm font-semibold text-zinc-100">{title}</h3>
                <p className="mt-1.5 text-xs leading-relaxed text-zinc-400">{desc}</p>
              </div>
            ))}
          </div>
            <p className="text-xs leading-relaxed text-zinc-400">
              <strong>Your responsibility:</strong> decide when events happen,
              create or choose receiving endpoints, verify delivery signatures,
              and process events idempotently.{" "}
              <strong>Hookstride&apos;s responsibility:</strong> reliably
              attempt delivery and show you the outcome.{" "}
              <Link href="/how-it-works" className="guide-link">
                Read the plain-English explanation →
              </Link>
            </p>
          <details data-doc-guide="" className="rounded-xl border border-zinc-800/90 bg-[#111113]">
            <summary className="cursor-pointer px-4 py-3 text-sm font-medium text-zinc-100">Explore application event use cases</summary>
            <div className="docs-guide-content border-t border-zinc-800/80 bg-[#0c0c0e] p-4">
              <section className="doc-section" id="event-use-cases">
            <SectionHead
              kicker="APPLICATION EVENTS"
              title="Use Hookstride for events across your systems"
            >
              Your systems decide what constitutes an event and how to process
              it.
            </SectionHead>
            <div className="guide-grid">
              {[
                [
                  "IOT & MONITORING",
                  "sensor.temperature.high",
                  "Deliver a device-gateway alert to your monitoring backend; MQTT-to-HTTP bridging remains outside Hookstride.",
                ],
                [
                  "TEAM COLLABORATION",
                  "task.updated",
                  "Notify a task automation or audit service after a committed change; your app still manages live collaboration.",
                ],
                [
                  "NOTIFICATIONS",
                  "notification.requested",
                  "Signal an email, SMS, or push worker; Hookstride is not the message sender.",
                ],
                [
                  "AI & AUTOMATION",
                  "document.processed",
                  "Trigger downstream processing when a service finishes a job.",
                ],
                [
                  "LOGISTICS",
                  "vehicle.arrived",
                  "Update a tracking service when a vehicle reaches a checkpoint.",
                ],
                [
                  "BOOKINGS",
                  "booking.confirmed",
                  "Notify scheduling or operations after a reservation changes state.",
                ],
              ].map(([label, event, description]) => (
                <article className="info-card" key={event}>
                  <span className="kicker">{label}</span>
                  <h3>
                    <code>{event}</code>
                  </h3>
                  <p>{description}</p>
                </article>
              ))}
            </div>
            <p className="muted-caption" id="realtime-boundary">
              Your backend defines and commits each business event. Hookstride
              handles signed delivery and retries; receiving applications verify
              signatures and safely handle repeated deliveries.
            </p>
          </section>
            </div>
          </details>
          <details data-doc-guide="" className="rounded-xl border border-zinc-800/90 bg-[#111113]">
            <summary className="cursor-pointer px-4 py-3 text-sm font-medium text-zinc-100">Send your first signed webhook</summary>
            <div className="docs-guide-content border-t border-zinc-800/80 bg-[#0c0c0e] p-4">
              <section className="doc-section" id="quickstart">
            <SectionHead kicker="GET STARTED" title="Send your first signed webhook">
              The core flow for sending your first signed webhook. You own the
              receiver and its business logic.
            </SectionHead>
            <div className="steps">
              <article className="step">
                <span className="step-number">01</span>
                <div className="step-icon">◎</div>
                <h3>Create an account</h3>
                <p>We create your project automatically.</p>
                <Link href="/login?signup=1">
                  Create your workspace <span aria-hidden="true">→</span>
                </Link>
              </article>
              <article className="step">
                <span className="step-number">02</span>
                <div className="step-icon">↗</div>
                <h3>Add a destination</h3>
                <p>
                  Add a public HTTPS POST receiver you control in Destinations.
                  Copy its destination ID and save its signing secret on the receiver.
                </p>
                <Link href="/dashboard">
                  Add your URL <span aria-hidden="true">→</span>
                </Link>
              </article>
              <article className="step">
                <span className="step-number">03</span>
                <div className="step-icon">⌘</div>
                <h3>Generate a key &amp; send</h3>
                <p>
                  Create a delivery API key for the same project. Set
                  <code> HOOKSTRIDE_API_KEY</code> in your terminal from your
                  secret store; don’t paste its value into the command below.
                </p>
                <Link href="/dashboard">
                  Get your key <span aria-hidden="true">→</span>
                </Link>
              </article>
            </div>
            <div className="info-card">
              <h3>Send a test event with cURL</h3>
              <p>
                Replace <code>DESTINATION_UUID</code> with the ID you copied.
                Use a <strong>project delivery API key</strong> to send, not a
                Control API token. The <strong>destination signing secret</strong> stays
                with your receiver; use it to{" "}
                <a href="#receive-webhooks">verify the signature</a> on the raw request body.
              </p>
              <CodeBlock id="guide-quickstart-curl">
                {productionExample("guide-send-curl", baseUrl)}
              </CodeBlock>
              <h3>Confirm delivery</h3>
              <p>
                An event ID in the API response means Hookstride accepted the
                event. In <Link href="/dashboard">Delivery Logs</Link>, open that
                event. A successful receipt shows <strong>Delivered</strong>{" "}
                and an HTTP 2xx attempt (for example, HTTP 200).
              </p>
              <p>
                If it’s pending, give it time; don’t send it again just to check.
                If it fails, open the attempt for the receiver’s HTTP status.
                Check that your URL accepts POST requests and that the receiver
                uses this destination’s signing secret.
              </p>
            </div>
          </section>
            </div>
          </details>
        </section>

          <section className="space-y-4 scroll-mt-24" id="cli-console">
            <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">CLI &amp; interactive console</h2>
            <div className="overflow-hidden rounded-xl border border-zinc-800 bg-[#111113]">
              <div className="border-b border-zinc-800 bg-[#0c0c0e] px-4 py-2 font-mono text-[11px] text-zinc-400">Install from PyPI &amp; authenticate with a Control token</div>
              <div className="space-y-3 p-4">
              <h3 className="guide-subheading">
                Install{" "}
                <button
                  type="button"
                  className="mini-copy docs-copy-icon"
                  data-copy-target="guide-cli-install"
                  aria-label="Copy CLI install command"
                ><DocsCopyGlyph /></button>
              </h3>
              <CodeBlock id="guide-cli-install">
                {"uv tool install hookstride-cli"}
              </CodeBlock>
              <h3 className="guide-subheading">
                CLI: run a command{" "}
                <button
                  type="button"
                  className="mini-copy docs-copy-icon"
                  data-copy-target="guide-cli-commands"
                  aria-label="Copy CLI commands"
                ><DocsCopyGlyph /></button>
              </h3>
              <CodeBlock id="guide-cli-commands">
                {[
                  "printf 'Control token: '",
                  "read -rs HOOKSTRIDE_CONTROL_TOKEN",
                  "printf '\\n'",
                  "export HOOKSTRIDE_CONTROL_TOKEN",
                  "hookstride --env production projects list",
                  "hookstride --env production projects use PROJECT_UUID",
                  "hookstride --env production events list",
                ].join("\n")}
              </CodeBlock>
              <h3 className="guide-subheading">
                Interactive console{" "}
                <button
                  type="button"
                  className="mini-copy docs-copy-icon"
                  data-copy-target="guide-console-commands"
                  aria-label="Copy console commands"
                ><DocsCopyGlyph /></button>
              </h3>
              <CodeBlock id="guide-console-commands">
                {[
                  "hookstride --env production console",
                  "auth login",
                  "show projects",
                  "use PROJECT_UUID",
                  "show events",
                  "exit",
                ].join("\n")}
              </CodeBlock>
              <p className="muted-caption">
                Use a <strong>Control API token</strong> from your dashboard,
                not a webhook API key. The CLI defaults to production;{" "}
                <code>--env dev</code> selects development. The console
                prompt shows <code>[production]</code> or{" "}
                <code>[production:project-id]</code>. Install from PyPI using
                the command above.
              </p>
              </div>
            </div>
          </section>
          <section className="space-y-4 scroll-mt-24" id="language-sdks" aria-labelledby="language-sdks-heading">
            <h2 id="language-sdks-heading" className="text-2xl font-semibold tracking-tight text-zinc-100">Language SDKs</h2>
            <p className="text-xs text-zinc-400">Clone <code className="font-mono text-zinc-200">quarj0/hookstride-sdks</code> once for source-installed SDKs.</p>
            <h3 className="guide-subheading">
              Get the SDK source{" "}
              <SdkCopyButton target="sdk-source-clone" label="Copy SDK source checkout commands" />
            </h3>
            <CodeBlock id="sdk-source-clone">{`git clone https://github.com/quarj0/hookstride-sdks.git\ncd hookstride-sdks`}</CodeBlock>
            <p>
              Set <code>HOOKSTRIDE_API_KEY</code> to your project delivery key and use
              a destination ID from the same project. Keep the key on your server.
            </p>
            <div className="space-y-2.5">
            {languageSdkExamples.map(({ id, name, runtime, code }) => {
              const setup = languageSdkSetup[id];
              return (
                <details className="rounded-xl border border-zinc-800/90 bg-[#111113]" key={id} id={`sdk-${id}`}>
                  <summary className="cursor-pointer px-4 py-3 text-sm font-medium text-zinc-100"><span>{name}</span> <span className="ml-2 font-mono text-[11px] text-zinc-500">{runtime}</span></summary>
                  <div className="space-y-3 border-t border-zinc-800/80 bg-[#0c0c0e] p-4">
                  <p className="text-xs text-zinc-400">{setup.note}</p>
                  {setup.commands.map(([label, command], index) => {
                    const target = id === "go" ? "sdk-install-go" : `sdk-install-${id}-${index}`;
                    return (
                      <div key={label}>
                        <h3 className="guide-subheading">
                          {label}{" "}
                          <SdkCopyButton target={target} label={`Copy ${name} ${label.toLowerCase()} command`} />
                        </h3>
                        <CodeBlock id={target}>{command}</CodeBlock>
                      </div>
                    );
                  })}
                  <h3 className="guide-subheading">
                    Send an event{" "}
                    <SdkCopyButton target={`sdk-example-${id}`} label={`Copy ${name} example`} />
                  </h3>
                  <CodeBlock id={`sdk-example-${id}`}>{code}</CodeBlock>
                  <p>
                    <Link className="guide-link" href={`https://github.com/quarj0/hookstride-sdks/tree/main/sdk/${id}`}>
                      {name} source on GitHub
                    </Link>
                    {id === "go" && <>
                      {" · "}
                      <Link className="guide-link" href="https://github.com/quarj0/hookstride-sdks/releases/tag/sdk%2Fgo%2Fv0.1.0">
                        Go release notes
                      </Link>
                    </>}
                  </p>
                  </div>
                </details>
              );
            })}
            </div>
            <p>Prefer to call the API directly? See the{" "}
              <Link className="guide-link" href="/docs#quickstart">HTTP quickstart</Link>.
            </p>
            <p>
              An accepted event is queued, not delivered. Check Delivery Logs for
              a successful HTTP attempt. For receivers, see{" "}
              <Link className="guide-link" href="/docs#receive-webhooks">signature verification</Link>.
            </p>
          </section>
        {/* Authentication & Scopes */}
        <section id="authentication" className="space-y-4 scroll-mt-24">
          <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
            Authentication &amp; API key scopes
          </h2>
          <p className="text-xs leading-relaxed text-zinc-400">
            Send events with a project API key (<code className="font-mono text-orange-300">whrk_...</code>).
            Administrative <code className="font-mono text-orange-300">/control/v2/</code> routes use a separate short-lived control token. Owners and administrators must complete MFA before receiving privileged credentials.
          </p>
          <div id="api-key-scopes" className="min-w-0 max-w-full overflow-x-auto rounded-xl border border-zinc-800/90 bg-[#111113] scroll-mt-24">
            <p className="px-3 py-2 text-xs text-zinc-400">Available permissions are shown when creating a project API key. Keys are limited to their issuing project, subject to endpoint and plan limits, and never grant account or workspace administration.</p>
            <table className="min-w-full divide-y divide-zinc-800/80 text-left text-xs">
              <thead className="bg-[#0c0c0e] font-mono text-[10px] uppercase text-zinc-500">
                <tr>
                  <th className="px-4 py-2.5">Scope</th>
                  <th className="px-4 py-2.5">Display name</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-800/60">
                {API_SCOPES.map(([scope, label]) => (
                  <tr key={scope}>
                    <td className="px-4 py-2 font-mono text-orange-300">{scope}</td>
                    <td className="px-4 py-2 text-zinc-300">{label}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <details data-doc-guide="" className="rounded-xl border border-zinc-800/90 bg-[#111113]">
            <summary className="cursor-pointer px-4 py-3 text-sm font-medium text-zinc-100">Provider connection credentials</summary>
            <div className="docs-guide-content border-t border-zinc-800/80 bg-[#0c0c0e] p-4">
              <section className="doc-section" id="provider-credentials">
            <SectionHead
              kicker="CREDENTIALS & PROVIDERS"
              title="Which keys go where?"
            >
              Do not mix API authentication keys, provider webhook verification
              secrets, and Hookstride&apos;s own keys. Here is where each value
              belongs.
            </SectionHead>
            <div className="error-table-wrap">
              <table className="error-table">
                <thead>
                  <tr>
                    <th scope="col">Value</th>
                    <th scope="col">Use and storage location</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>
                      Hookstride project API key <code>whrk_...</code>
                    </td>
                    <td>
                      Generate in{" "}
                      <Link className="guide-link" href="/dashboard">
                        Dashboard → API keys
                      </Link>
                      . Store in the <strong>sending backend</strong> as{" "}
                      <code>HOOKSTRIDE_API_KEY</code>, used for{" "}
                      <code>POST /api/v2/events/</code>.
                    </td>
                  </tr>
                  <tr>
                    <td>Hookstride destination signing secret</td>
                    <td>
                      Shown once when you{" "}
                      <Link className="guide-link" href="/dashboard">
                        create a destination
                      </Link>
                      . Store in the <strong>receiving backend</strong> as{" "}
                      <code>HOOKSTRIDE_SIGNING_SECRET</code>. It verifies
                      requests signed by Hookstride.
                    </td>
                  </tr>
                  <tr>
                    <td>
                      Stripe publishable <code>pk_...</code> and secret API key{" "}
                      <code>sk_...</code>
                    </td>
                    <td>
                      Publishable key: your <strong>checkout frontend</strong>.
                      Secret API key: your{" "}
                      <strong>backend&apos;s secret store</strong>. Neither is
                      required for outgoing Hookstride events.
                    </td>
                  </tr>
                  <tr>
                    <td>
                      Stripe webhook signing secret <code>whsec_...</code>
                    </td>
                    <td>
                      Configure on the optional Stripe incoming source once its
                      generated gateway URL is registered with Stripe; otherwise
                      keep this secret in your own Stripe receiver.
                    </td>
                  </tr>
                  <tr>
                    <td>Paystack public and secret keys</td>
                    <td>
                      Public key in the checkout frontend; API secret key in
                      your backend. For incoming verification, prefer the
                      Paystack endpoint&apos;s dedicated <code>whsec_...</code>
                      webhook secret. Legacy signature mode may instead require
                      a full-access <code>sk_...</code> API key; evaluate that
                      credential-sharing risk before enabling it.
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div className="info-card">
              <h3>Using Hookstride to send your own events</h3>
              <p>
                <strong>Example:</strong> ABC Store at <code>shop.example</code>{" "}
                accepts payments using Stripe. The store keeps its Stripe API
                key on its own backend, verifies the payment, then submits{" "}
                <code>order.paid</code> to Hookstride using only its Hookstride
                project API key. Hookstride delivers the event to the
                fulfillment endpoint, which verifies the destination signing
                secret.
              </p>
              <p>
                <strong>
                  Your upstream provider keys stay in your own backend for this
                  outgoing workflow. Hookstride needs only your project API key
                  to accept the event.
                </strong>{" "}
                See{" "}
                <a className="guide-link" href="#send-events">
                  sending events
                </a>{" "}
                and{" "}
                <a className="guide-link" href="#receive-webhooks">
                  receiving deliveries
                </a>
                .
              </p>
            </div>
            <h3 className="guide-subheading">
              Route incoming provider webhooks
            </h3>
            <p>
              To configure incoming routing, open{" "}
              <Link className="guide-link" href="/dashboard">
                Dashboard → Connections
              </Link>{" "}
              and choose a provider and destination. For Stripe, register the
              generated inactive source URL with Stripe, obtain its{" "}
              <code>whsec_...</code> secret, save it in Hookstride and activate
              the source only after a route is configured.
            </p>
            <div className="guide-grid">
              <article className="info-card">
                <span className="kicker">STRIPE</span>
                <h3>
                  Use the <code>whsec_...</code> secret
                </h3>
                <p>
                  Do not paste the Stripe <code>sk_...</code> API key into the
                  signing-secret field. Configure the verified webhook
                  destination and an active route before enabling the source.
                </p>
              </article>
              <article className="info-card">
                <span className="kicker">PAYSTACK</span>
                <h3>Understand the access required</h3>
                <p>
                  Prefer Paystack&apos;s dedicated <code>whsec_...</code>
                  endpoint signing secret for timestamped webhooks. Older
                  <code> X-Paystack-Signature</code> endpoints may require the
                  full-access API secret key; do not share it without assessing
                  the risk. You can also verify Paystack events in your own
                  backend and send outgoing Hookstride events.
                </p>
              </article>
              <article className="info-card">
                <span className="kicker">SHOPIFY</span>
                <h3>Verify Shopify store events</h3>
                <p>
                  Check your project’s Connections page for Shopify. If setup
                  is available, choose an active default destination and enter
                  your Shopify app signing secret. Hookstride provides the webhook
                  URL to register with Shopify. Send a test from Shopify and
                  confirm it reaches the destination.
                </p>
                <p>
                  Verification uses <code>X-Shopify-Hmac-Sha256</code>, a
                  Base64-encoded HMAC-SHA256 of the raw request body. Configure
                  event subscription routing using <code>shopify.event</code>{" "}
                  or a wildcard. Do not use a store access token as the signing
                  secret.
                </p>
              </article>
            </div>
            <div className="info-card">
              <h3>Connect events from other services</h3>
              <p>
                Use a Custom incoming connection for your own applications,
                internal services or compatible external senders. Create the
                connection, configure its signing secret in your sender and
                sign raw JSON requests using Hookstride&apos;s documented
                timestamped HMAC format. Hookstride verifies the signature
                before applying the configured routing rules. For third-party
                providers using an unsupported signature format, verify their
                webhooks in your backend and submit the verified events through
                the outgoing API.
              </p>
            </div>
          </section>
            </div>
          </details>
          <details data-doc-guide="" className="rounded-xl border border-zinc-800/90 bg-[#111113]">
            <summary className="cursor-pointer px-4 py-3 text-sm font-medium text-zinc-100">Incoming routing and payload transformations</summary>
            <div className="docs-guide-content border-t border-zinc-800/80 bg-[#0c0c0e] p-4">
              <section className="doc-section" id="inbound-routing">
            <SectionHead
              kicker="INBOUND GATEWAY"
              title="One URL. Multiple destinations."
            >
              Receive signed events from external services and route them to the
              right application.
            </SectionHead>
            <div className="steps">
              <article className="step">
                <span className="step-number">01</span>
                <h3>Connect your sender</h3>
                <p>
                  Create a source in the dashboard and copy its gateway URL into
                  the sender&apos;s webhook settings.
                </p>
                <Link href="/dashboard">
                  Connect a source <span aria-hidden="true">→</span>
                </Link>
              </article>
              <article className="step">
                <span className="step-number">02</span>
                <h3>Choose destinations</h3>
                <p>
                  Add destinations within your project and fan-out limits.
                  Route by event type, an exact JSON field value where supported,
                  or a trusted reference. Shopify uses event subscriptions.
                </p>
                <Link href="/dashboard">
                  Manage destinations <span aria-hidden="true">→</span>
                </Link>
              </article>
              <article className="step">
                <span className="step-number">03</span>
                <h3>Let delivery run</h3>
                <p>
                  Each matching destination receives a signed event with
                  retries, history and replay.
                </p>
                <a href="#ingress">
                  Explore inbound endpoints <span aria-hidden="true">→</span>
                </a>
              </article>
            </div>
            <div className="info-card">
              <h3>Gateway URL format</h3>
              <div className="inline-code multi-line">
                {baseUrl}/ingest/v2/SOURCE_UUID/
              </div>
              <p className="muted-caption">
                Use the webhook URL shown in Connections, not the outgoing API
                URL. For other senders, use a trusted adapter that verifies
                their signatures, or send events from your backend with the
                outgoing API.
              </p>
            </div>
            <div className="info-card">
              <h3>Trusted reference routing</h3>
              <p>
                Reference-mode integrations register a reference before the
                upstream sender creates the event. The binding selects the
                destination. Event-rule sources use a separate routing model.
              </p>
              <p className="muted-caption">
                Use a short-lived control token and explicit project ID to list,
                create or delete bindings and issue, rotate or revoke registration
                keys. For backend registration, use the restricted key for the
                exact source and destination; send only the reference. Retry the
                same reference after a retryable error before sending its event.
                Verify the v2 deployment and source mode before migration.
              </p>
              <a className="guide-link" href="#endpoint-post-control-v2-projects-project-id-incoming-bindings">
                Register a trusted reference →
              </a>
              <a className="guide-link" href="#endpoint-post-control-v2-incoming-register-reference">
                Register from your backend →
              </a>
            </div>
            <div className="info-card" id="advanced-routing">
              <h3>Advanced routing conditions</h3>
              <p>For eligible rule-based incoming sources, select Use advanced conditions when creating a route. Combine one to five conditions with <code>all</code> (every rule) or <code>any</code> (at least one rule). The event pattern must also match.</p>
              <pre className="json-preview" tabIndex={0} aria-label="Code example"><code>{JSON.stringify({"mode":"all","rules":[{"path":"data.status","op":"eq","value":"paid"},{"path":"data.id","op":"exists"}]}, null, 2)}</code></pre>
              <p>Use <code>eq</code> for typed scalar equality and <code>exists</code> to check field presence, including explicit null. Missing fields do not match equality. Numbers, strings and booleans are distinct. Use dotted object paths, not arrays or scripts. Do not combine advanced conditions with the legacy field selector.</p>
              <p>Availability is source-specific. API integrations must first check the selected source advertises advanced_conditions: true and confirm the returned saved conditions before submitting events. If the capability is absent or false, use the supported routing options.</p>
              <a className="guide-link" href="#endpoint-post-control-v2-projects-project-id-incoming-routes">Routing API example →</a>
            </div>
            <div className="info-card" id="payload-transformation">
              <span id="destination-payload-format" aria-hidden="true" />
              <h3>Choose a destination payload format</h3>
              <p>Where supported, open your project’s Destinations, select a destination, then open Delivery settings.</p>
              <ul>
                <li><strong>Standard envelope:</strong> event metadata with the JSON payload in <code>data</code>.</li>
                <li><strong>Original JSON:</strong> the event payload without the envelope, encoded again as JSON. It is not a copy of the upstream request bytes.</li>
                <li><strong>Field map:</strong> use up to 24 nonoverlapping output fields from supported event fields, payload paths, and scalar constants. Missing source fields become null. Mapping does not run scripts.</li>
              </ul>
              <p>Verify the Hookstride signature against the exact bytes your receiver gets, using that destination’s signing secret rather than the upstream provider’s secret.</p>
              <pre className="json-preview" tabIndex={0} aria-label="Code example"><code>{JSON.stringify({"payload_format":"mapped","field_map":{"order_id":"payload.data.id","event":"event.type"},"event_type":"order.completed","payload":{"data":{"id":"example-123","status":"paid"}}}, null, 2)}</code></pre>
              <p>Where Preview delivery payload is available, use a synthetic sample and select Preview JSON before saving delivery settings. API integrations must first check preview availability. The preview returns the rendered body and byte count with fixed example event metadata. It never sends a webhook, creates an event, saves configuration or consumes event allowance.</p>
              <a className="guide-link" href="#endpoint-post-control-v2-projects-project-id-delivery-preview">Preview API example →</a>
            </div>
            <div className="info-card">
              <h3>Routing and delivery options</h3>
              <p>
                Event-type rules can match exact types or supported wildcard
                patterns. Sources supporting JSON selectors can add an exact
                field match; event-only Custom sources and Shopify do not accept
                those selectors. Reference routing uses registered references
                instead of matching general event rules.
              </p>
              <p>
                Outbound fan-out supports shared or destination-specific event
                types and payloads. Where delivery contracts are available,
                choose a signed envelope, original JSON or bounded mapped JSON,
                with optional Bearer or X-Api-Key authentication. Signatures
                authenticate the actual outgoing body, not the upstream
                provider&apos;s original signature.
              </p>
              <p>
                <a className="guide-link" href="#endpoint-post-api-v2-events-fanout">Fan-out API →</a>
                {" · "}
                <a className="guide-link" href="#endpoint-post-control-v2-projects-project-id-destinations-destination-id-delivery">Delivery contract API →</a>
                {" · "}
                <Link className="guide-link" href="/integrations#routing-title">Integration overview →</Link>
              </p>
            </div>
          </section>
            </div>
          </details>
        </section>

        {/* Security & Retries */}
        <section id="webhook-security" className="space-y-4 scroll-mt-24">
          <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
            Signing &amp; automatic retries
          </h2>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="min-w-0 space-y-2 rounded-xl border border-zinc-800/90 bg-[#111113] p-5">
              <div className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
                <ShieldCheck className="h-4 w-4 text-emerald-400" />
                Verify every payload
              </div>
              <p className="text-xs leading-relaxed text-zinc-400">For legacy HMAC deliveries, use the exact raw body and the X-Webhook-Timestamp and X-Webhook-Signature headers. Compare in constant time, check timestamp tolerance, and deduplicate by webhook ID. Standard Webhooks uses a separate signature format.</p>
              <pre className="max-w-full overflow-x-auto rounded-lg border border-zinc-800 bg-[#09090b] p-3 font-mono text-[11px] text-orange-300" tabIndex={0} aria-label="Legacy signing formula">
                <code>v1 = HMAC_SHA256(secret, timestamp + &quot;.&quot; + raw_body)</code>
              </pre>
            </div>
            <div className="space-y-3 rounded-xl border border-zinc-800/90 bg-[#111113] p-5">
              <div className="text-sm font-semibold text-zinc-100">Default retry schedule</div>
              <p className="text-xs leading-relaxed text-zinc-400">Eligible transient failures retry with backoff. Delivery is at least once; make your receiver idempotent.</p>
              <div className="flex flex-wrap gap-2 font-mono text-xs">
                {["30s", "2m", "10m", "1h", "6h", "Failed"].map((step) => (
                  <span key={step} className="rounded-md border border-zinc-800 bg-[#09090b] px-2.5 py-1 text-zinc-300">
                    {step}
                  </span>
                ))}
              </div>
            </div>
          </div>
          <details data-doc-guide="" className="rounded-xl border border-zinc-800/90 bg-[#111113]">
            <summary className="cursor-pointer px-4 py-3 text-sm font-medium text-zinc-100">Send events and fan-out</summary>
            <div className="docs-guide-content border-t border-zinc-800/80 bg-[#0c0c0e] p-4">
              <section className="doc-section" id="send-events">
            <SectionHead
              kicker="SENDING"
              title="Send an event from your backend"
            >
              Your server calls Hookstride after the business action succeeds.
              Keep credentials out of the browser and mobile app.
            </SectionHead>
            <div className="info-card">
              <h3>Before you send</h3>
              <p>
                Create a destination under{" "}
                <Link className="guide-link" href="/dashboard">
                  Destinations
                </Link>
                . Save the returned endpoint UUID and signing secret. Then
                create an API key under{" "}
                <Link className="guide-link" href="/dashboard">
                  API keys
                </Link>
                .
              </p>
              <p>
                Set <code>HOOKSTRIDE_API_KEY</code> and{" "}
                <code>HOOKSTRIDE_ENDPOINT_ID</code> in your server&apos;s
                environment. The endpoint UUID identifies which destination
                receives this event; it is different from your API key.
              </p>
            </div>
            <h3 className="guide-subheading">
              cURL: create a receiver destination{" "}
              <button
                type="button"
                className="mini-copy docs-copy-icon"
                data-copy-target="code-receiver"
                aria-label="Copy receiver cURL example"
              ><DocsCopyGlyph /></button>
            </h3>
            <CodeBlock id="code-receiver">
              {receiver.replaceAll("https://api.example.com", baseUrl)}
            </CodeBlock>
            <h3 className="guide-subheading">
              cURL: send a booking-confirmed event{" "}
              <button
                type="button"
                className="mini-copy docs-copy-icon"
                data-copy-target="guide-send-curl"
                aria-label="Copy sending cURL example"
              ><DocsCopyGlyph /></button>
            </h3>
            <CodeBlock id="guide-send-curl">
              {productionExample("guide-send-curl", baseUrl)}
            </CodeBlock>
            <div className="info-card">
              <h3>Send to multiple destinations (optional)</h3>
              <p>
                Use <code>POST /api/v2/events/fanout/</code> to notify two or
                more destinations. Each destination can have its own event type
                and payload, even when both destinations use the same URL. You
                can also send the same event to every destination with
                <code> endpoints</code>, <code>event_type</code> and
                <code> payload</code>. Supply an <code>Idempotency-Key</code>.
                Each recipient gets an independently retried event and consumes
                one event from the existing allowance under existing event-based terms.
                Invalid destinations reject the request. When the allowance is
                exhausted, a commissioned credit-hold runtime can accept the
                whole eligible batch as a durable hold; otherwise the request
                is rejected. See <a className="guide-link" href="#credit-metering">credit metering and continuity</a>.
              </p>
              <p>
                <strong>
                  Example 1: Same event and payload for all destinations
                </strong>
              </p>
              <CodeBlock id="guide-send-fanout-shared">{`curl -X POST '${baseUrl}/api/v2/events/fanout/' -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" -H 'Content-Type: application/json' -H 'Idempotency-Key: booking-BK-1042-notify-all' -d '{"endpoints":["DESTINATION_UUID_1","DESTINATION_UUID_2"],"event_type":"booking.confirmed","payload":{"booking_id":"BK-1042"}}'`}</CodeBlock>
              <p>
                <strong>
                  Example 2: Different event and payload for each destination
                </strong>
              </p>
              <CodeBlock id="guide-send-fanout">{`curl -X POST '${baseUrl}/api/v2/events/fanout/' -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" -H 'Content-Type: application/json' -H 'Idempotency-Key: booking-BK-1042-and-alert-AL-100' -d '{"deliveries":[{"endpoint":"DESTINATION_UUID_1","event_type":"booking.confirmed","payload":{"booking_id":"BK-1042"}},{"endpoint":"DESTINATION_UUID_2","event_type":"device.alert","payload":{"device_id":"AL-100"}}]}'`}</CodeBlock>
            </div>
            <h3 className="guide-subheading">
              cURL: task collaboration event{" "}
              <button
                type="button"
                className="mini-copy docs-copy-icon"
                data-copy-target="guide-send-task"
                aria-label="Copy task update cURL example"
              ><DocsCopyGlyph /></button>
            </h3>
            <CodeBlock id="guide-send-task">{`curl -X POST '${baseUrl}/api/v2/events/' -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" -H 'Content-Type: application/json' -H 'Idempotency-Key: task-T-104-updated' -d '{"endpoint":"DESTINATION_UUID","event_type":"task.updated","payload":{"task_id":"T-104","status":"done"}}'`}</CodeBlock>
            <h3 className="guide-subheading">
              cURL: IoT gateway alert{" "}
              <button
                type="button"
                className="mini-copy docs-copy-icon"
                data-copy-target="guide-send-sensor"
                aria-label="Copy IoT event cURL example"
              ><DocsCopyGlyph /></button>
            </h3>
            <CodeBlock id="guide-send-sensor">{`curl -X POST '${baseUrl}/api/v2/events/' -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" -H 'Content-Type: application/json' -H 'Idempotency-Key: alert-SENSOR-7-20261103' -d '{"endpoint":"DESTINATION_UUID","event_type":"sensor.temperature.high","payload":{"device_id":"SENSOR-7","temperature_c":42.8}}'`}</CodeBlock>
            <h3 className="guide-subheading">
              Python backend (FastAPI, Django or other services){" "}
              <button
                type="button"
                className="mini-copy docs-copy-icon"
                data-copy-target="guide-send-python"
                aria-label="Copy Python backend example"
              ><DocsCopyGlyph /></button>
            </h3>
            <CodeBlock id="guide-send-python">
              {productionExample("guide-send-python", baseUrl)}
            </CodeBlock>
            <h3 className="guide-subheading">
              JavaScript / Node.js backend{" "}
              <button
                type="button"
                className="mini-copy docs-copy-icon"
                data-copy-target="guide-send-javascript"
                aria-label="Copy JavaScript backend example"
              ><DocsCopyGlyph /></button>
            </h3>
            <CodeBlock id="guide-send-javascript">
              {productionExample("guide-send-javascript", baseUrl)}
            </CodeBlock>
            <p className="muted-caption">
              Call these examples only after the business state is committed.
              For critical events, use a durable outbox in your own database so
              a temporary network failure while calling Hookstride can be
              retried safely.
            </p>
          </section>
            </div>
          </details>
          <details data-doc-guide="" className="rounded-xl border border-zinc-800/90 bg-[#111113]">
            <summary className="cursor-pointer px-4 py-3 text-sm font-medium text-zinc-100">Receive and verify webhooks</summary>
            <div className="docs-guide-content border-t border-zinc-800/80 bg-[#0c0c0e] p-4">
              <section className="doc-section" id="receive-webhooks">
            <SectionHead
              kicker="RECEIVING"
              title="Build the destination that gets the webhook"
            >
              Hookstride sends signed HTTP POST requests to a URL you control.
              The destination is a receiving route—not your homepage or
              Hookstride&apos;s API.
            </SectionHead>
            <div className="info-card">
              <h3>Example: an online store receiver</h3>
              <p>
                If your website is <code>shop.example</code>, you might
                implement{" "}
                <code>https://api.shop.example/webhooks/hookstride/</code> in
                your backend. This is an illustrative URL: Hookstride cannot
                create the route in your application.
              </p>
              <p>
                When registering a destination, save its{" "}
                <strong>one-time signing secret</strong> on the receiving server
                as <code>HOOKSTRIDE_SIGNING_SECRET</code>. This secret is{" "}
                <strong>not</strong> your project API key.
              </p>
            </div>
            <h3 className="guide-subheading">FastAPI / Python receiver example</h3>
              <p>
                Install FastAPI and an ASGI server, then add this route to your app.
                This verification example intentionally returns HTTP 503 until you
                implement a durable, unique-ID receipt store and background processor.
                Acknowledge with 2xx only after the event is safely persisted.
              </p>
              <button
                type="button"
                className="mini-copy docs-copy-icon"
                data-copy-target="guide-receive-fastapi"
                aria-label="Copy FastAPI receiver"
              ><DocsCopyGlyph /></button>
              <CodeBlock id="guide-receive-fastapi">
                {productionExample("guide-receive-fastapi", baseUrl)}
              </CodeBlock>
            <details className="guide-framework" id="django-receiver-example">
              <summary>Django / Python receiver example</summary>
            <h3 className="guide-subheading">
              1. Django model: durable, duplicate-safe receipt{" "}
              <button
                type="button"
                className="mini-copy docs-copy-icon"
                data-copy-target="guide-receive-django-model"
                aria-label="Copy Django receipt model"
              ><DocsCopyGlyph /></button>
            </h3>
            <CodeBlock id="guide-receive-django-model">
              {productionExample("guide-receive-django-model", baseUrl)}
            </CodeBlock>
            <h3 className="guide-subheading">
              2. Django view: verify before accepting{" "}
              <button
                type="button"
                className="mini-copy docs-copy-icon"
                data-copy-target="guide-receive-django-view"
                aria-label="Copy Django receiver view"
              ><DocsCopyGlyph /></button>
            </h3>
            <CodeBlock id="guide-receive-django-view">
              {productionExample("guide-receive-django-view", baseUrl)}
            </CodeBlock>
            <h3 className="guide-subheading">
              3. Django URL{" "}
              <button
                type="button"
                className="mini-copy docs-copy-icon"
                data-copy-target="guide-receive-django-url"
                aria-label="Copy Django receiver URL"
              ><DocsCopyGlyph /></button>
            </h3>
            <CodeBlock id="guide-receive-django-url">
              {productionExample("guide-receive-django-url", baseUrl)}
            </CodeBlock>
            <p className="muted-caption">
              This example <strong>durably accepts</strong> a verified event; it
              does not send tickets or emails by itself. Add a worker to process
              pending receipts and mark them processed after your business
              operation succeeds. Make that operation idempotent, recover
              unprocessed receipts, and return HTTP 5xx when you cannot safely
              persist the event.
            </p>
            </details>
            <details className="guide-framework">
              <summary>Express / Node.js receiver example</summary>
              <p>
                Verify the raw body and signature before processing. Add a
                durable receipt store for production.
              </p>
              <button
                type="button"
                className="mini-copy docs-copy-icon"
                data-copy-target="guide-receive-express"
                aria-label="Copy Express receiver"
              ><DocsCopyGlyph /></button>
              <CodeBlock id="guide-receive-express">
                {productionExample("guide-receive-express", baseUrl)}
              </CodeBlock>
            </details>
            <details className="guide-framework">
              <summary>Laravel / PHP receiver example</summary>
              <p>
                Validate the timestamp, raw body and HMAC using the destination
                signing secret.
              </p>
              <button
                type="button"
                className="mini-copy docs-copy-icon"
                data-copy-target="guide-receive-laravel"
                aria-label="Copy Laravel receiver"
              ><DocsCopyGlyph /></button>
              <CodeBlock id="guide-receive-laravel">
                {productionExample("guide-receive-laravel", baseUrl)}
              </CodeBlock>
            </details>
          </section>
            </div>
          </details>
          <details data-doc-guide="" className="rounded-xl border border-zinc-800/90 bg-[#111113]">
            <summary className="cursor-pointer px-4 py-3 text-sm font-medium text-zinc-100">Delivery recovery and diagnostics</summary>
            <div className="docs-guide-content border-t border-zinc-800/80 bg-[#0c0c0e] p-4">
              <section className="doc-section" id="delivery-recovery">
            <SectionHead kicker="OPERATIONS" title="Recover and troubleshoot deliveries">
              Know what was accepted, what reached your receiver, and what to do next.
            </SectionHead>
            <div className="guide-grid">
              <article className="info-card">
                <h3>Accepted is not delivered</h3>
                <p>
                  A successful event submission means the event has been stored
                  and queued. Inspect its status and attempts before assuming
                  your receiver processed it. Pending events may still be waiting
                  for delivery or a retry.
                </p>
              </article>
              <article className="info-card">
                <h3>Retry a submission safely</h3>
                <p>
                  Use a stable <code>Idempotency-Key</code> for each logical
                  event. After a timeout or uncertain response, retry the same
                  endpoint, key and payload. Respect temporary backpressure and
                  any returned <code>Retry-After</code> header. Check your
                  allowance when a quota error is returned.
                </p>
              </article>
              <article className="info-card">
                <h3>Recover a terminal event</h3>
                <p>
                  Inspect the receiver response and resolve the underlying
                  failure first. Replay creates a new event linked to the
                  original; it is not the same as an automatic delivery retry.
                  A new replay consumes allowance. Check that your receiver can
                  safely process repeated business events.
                </p>
                <a className="guide-link" href="#endpoint-post-api-v2-events-id-replay">
                  Replay API reference →
                </a>
              </article>
              <article className="info-card">
                <h3>Understand delivery metrics</h3>
                <p>
                  Compare pending, delivered and failed events with delivery
                  attempts. One event can have multiple attempts. A terminal
                  success rate excludes pending events, and attempt timing is
                  not the same as API acceptance latency.
                  When available, Analytics separates ready-queue wait,
                  internal pre-dispatch and receiver response measurements.
                  These are attempt averages, not a service-level latency
                  promise or a substitute for end-to-end application timing.
                </p>
                <a className="guide-link" href="#endpoint-get-api-v2-delivery-metrics">
                  Metrics API reference →
                </a>
              </article>
            </div>
            <h3>Recovery workflow</h3>
            <ol className="space-y-2">
              <li>Open the relevant project and inspect its deliveries.</li>
              <li>Check the destination URL, receiver logs and failed attempts.</li>
              <li>Fix the receiver and allow scheduled retries to run.</li>
              <li>Replay a retained terminal event if recovery is still needed.</li>
              <li>Verify the new event outcome and the receiver's business result.</li>
            </ol>
            <p className="muted-caption">
              Never put API keys or signing secrets in browser code. Event and
              attempt history is subject to retention; record important business
              identifiers in your own application.
            </p>
          </section>
            </div>
          </details>
        </section>


        <section id="credit-metering" className="space-y-4 scroll-mt-24">
          <SectionHead kicker="BILLING &amp; DELIVERY" title="Credit metering &amp; delivery continuity">
            Keep accepted delivery work separate from billing exhaustion. The new
            payload-credit model is planned; existing purchased event-based terms
            remain unchanged until the applicable revised plan is commissioned.
          </SectionHead>
          <div className="info-card">
            <h3>Planned payload-credit calculation</h3>
            <p>Under the new metering terms, each accepted uncompressed payload is
              charged at one credit per started 64 KiB, minimum one, up to 256 KiB
              (four credits). Lossless storage compression does not reduce the
              billed byte length. Larger payloads are not accepted.</p>
            <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {[
                ["0–64 KiB", "1 credit"], ["Over 64–128 KiB", "2 credits"],
                ["Over 128–192 KiB", "3 credits"], ["Over 192–256 KiB", "4 credits"],
              ].map(([band, charge]) => (
                <div key={band} className="min-w-0 rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2">
                  <dt className="font-mono text-xs text-zinc-400">{band}</dt>
                  <dd className="text-sm font-semibold text-zinc-100">{charge}</dd>
                </div>
              ))}
            </dl>
            <ul>
              <li>Outbound fan-out: charge per accepted destination. A 100 KiB
                payload delivered to three destinations uses six credits under
                the new metering terms.</li>
              <li>Inbound: charge once per distinct accepted notification,
                regardless of matching destinations.</li>
              <li>Manual replay is a new admission. Automatic retries, same-ID
                automatic recovery and valid idempotent duplicates consume no
                additional credits. Testing usage is separate from Production.</li>
            </ul>
            <p>Confirm the current purchase terms in workspace billing. There
              are no surprise postpaid overages.</p>
            <Link href="/billing-policy" className="guide-link">Read the billing policy →</Link>
          </div>
          <div className="info-card">
            <h3>Exhaustion and durable held events</h3>
            <p>Already-funded deliveries continue according to their normal
              delivery and safety policies even when credits run out. A
              commissioned Go Production deployment may accept eligible new
              events into a bounded hold for up to 24 hours. New outbound single
              and fan-out callers must opt in to the additive held receipt by
              sending <code>X-Hookstride-Accept-Held-Events: 1</code>.
              Existing callers without this header receive a retryable rejection
              instead of an unexpected held success. Signed inbound callbacks
              follow their verified provider contract and do not require the header.</p>
            <CodeBlock id="credit-hold-send-curl">{[
              `curl -X POST '${baseUrl}/api/v2/events/'`,
              '  -H "Authorization: Bearer $HOOKSTRIDE_API_KEY"',
              "  -H 'Content-Type: application/json'",
              "  -H 'Idempotency-Key: order-1042-paid'",
              "  -H 'X-Hookstride-Accept-Held-Events: 1'",
              `  -d '{"endpoint":"DESTINATION_UUID","event_type":"order.paid","payload":{"order_id":"1042"}}'`,
            ].join(" \\\n")}</CodeBlock>
            <p>The normal funded receipt is HTTP 201 with status <code>pending</code>.
              HTTP 202 indicates an eligible event was durably held, not yet
              funded or dispatched. Relevant fields of a held receipt:</p>
            <CodeBlock id="credit-hold-receipt">{JSON.stringify({
              id:"EVENT_UUID",status:"held_for_credits",
              credit_hold_expires_at:"2026-12-26T19:00:00Z",
            }, null, 2)}</CodeBlock>
            <p>Once eligible credits are replenished before the immutable
              deadline, the runtime charges the original admission once and
              releases the same event ID without recomputing the route.
              If funding does not arrive by the deadline, status becomes
              <code> expired_for_credits</code>. The payload is scrubbed, no
              delivery or charge occurs, and the owner receives an aggregate
              notification. A later top-up cannot revive or replay the expired
              event; a new application event/key is required if resubmission is
              appropriate. The event detail/list and statistics expose hold
              status and expiry. Availability depends on runtime commissioning.</p>
            <p>If a safe hold cannot be made, the service rejects the request.
              A full hold buffer returns HTTP 429 with <code>Retry-After: 60</code>
              and the code below. No event was accepted or charged.</p>
            <CodeBlock id="credit-hold-overflow">{`HTTP/1.1 429 Too Many Requests
Retry-After: 60
Content-Type: application/json

{"code":"CREDIT_HOLD_BUFFER_FULL","detail":"No event was accepted; credit hold capacity is full. Retry after replenishing credits or capacity becomes available."}`}</CodeBlock>
          </div>
          <div className="info-card">
            <h3>Intake response and retry safety</h3>
            <ul>
              <li><strong>201:</strong> new funded admission, status pending; not
                proof of receiver delivery.</li>
              <li><strong>202:</strong> eligible held admission in a commissioned
                deployment, with expiry; do not submit a second event.</li>
              <li><strong>200:</strong> an identical scoped idempotent submission
                returns the original receipt; no new charge.</li>
              <li><strong>409:</strong> a conflicting idempotency key. Retry the
                same original submission, or use a new key only for a genuinely
                new logical event.</li>
              <li><strong>400 or 413:</strong> invalid/too-large data or oversized
                request body; correct the payload before submitting again.</li>
              <li><strong>429:</strong> exhausted allowance, rate limit or hold
                capacity; honor Retry-After with backoff and reuse the original
                Idempotency-Key for the same event.</li>
            </ul>
            <a className="guide-link" href="#endpoint-post-api-v2-events">Send event API →</a>
          </div>
        </section>

        <ReferenceContent embedded />

        <DocsFooter />
      </main>
    </DocsShell>
  );
}
