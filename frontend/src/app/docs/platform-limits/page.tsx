import Link from "next/link";
import { AcquisitionPage } from "@/components/acquisition-page";
import { publicMetadata } from "@/lib/public-metadata";

const title = "Platform limits and delivery behavior";
const description = "Understand webhook intake limits, delivery retries, ordering, usage and operational safeguards before integrating Hookstride.";
export const metadata = publicMetadata(title, description, "/docs/platform-limits");

export default function PlatformLimitsPage() {
  return <AcquisitionPage title={title} description={description} eyebrow="DEVELOPER DOCUMENTATION">
    <section className="acq-section">
      <h2>Request and delivery limits</h2>
      <p>The following are reference defaults for the legacy API configuration, not guaranteed limits for every deployment or project. Effective configuration and provider-specific constraints may differ.</p>
      <dl>
        <dt><strong>Outbound JSON payload</strong></dt><dd>256 KiB by default.</dd>
        <dt><strong>Fan-out</strong></dt><dd>Up to 25 destinations per submission by default. Destinations must be distinct, active and belong to the project.</dd>
        <dt><strong>Destination request timeout</strong></dt><dd>10 seconds by default.</dd>
        <dt><strong>Delivery attempts</strong></dt><dd>Up to 6 by default; only eligible failures are retried.</dd>
        <dt><strong>Response body capture</strong></dt><dd>4,096 bytes by default.</dd>
        <dt><strong>Rate and concurrency limits</strong></dt><dd>Intake is rate-limited and delivery capacity is bounded. Respect rate-limit responses and backpressure. A fixed throughput or concurrency commitment is not implied.</dd>
      </dl>
      <p><Link href="/docs/reference">Read the API reference</Link> for endpoint-specific request and error behavior.</p>
    </section>
    <section className="acq-section">
      <h2>Delivery semantics and recovery</h2>
      <p>Delivery is asynchronous and at least once. A lost response can trigger another attempt, so receivers should verify signatures and process stable event identifiers idempotently. Do not depend on strict delivery ordering. Eligible failures are retried with backoff; delivery is not guaranteed to succeed.</p>
      <p>Reuse the same idempotency key and unchanged payload for uncertain submissions within the applicable deduplication window. Retained failures can be replayed when eligible; a replay is not an indefinite backup. A fixed retry duration or deduplication lifetime is not promised here.</p>
      <p><Link href="/guides/at-least-once-delivery-and-idempotency">Read the delivery and idempotency guide</Link>.</p>
    </section>
    <section className="acq-section">
      <h2>Plan and usage limits</h2>
      <p>New outbound events and manual replays count as one event each; outbound fan-out counts one event per destination. Incoming gateway intake counts each distinct accepted notification once. Automatic retries and valid idempotent duplicates do not count as additional events. Check the selected project’s Billing or Usage page for the applicable balance and period.</p>
      <p>Free project admission permits one active project; additional projects require an eligible paid entitlement. Standard plan resource limits are listed in the pricing cards; the effective limits and entitlements for your workspace depend on its active plan and deployed configuration. Check the <Link href="/#pricing">pricing comparison</Link> and <Link href="/billing-policy">billing policy</Link> before purchasing.</p>
    </section>
    <section className="acq-section">
      <h2>Security and operational transparency</h2>
      <p>Review the <Link href="/security">technical security model</Link>, <Link href="/privacy">privacy policy</Link> and <Link href="/subprocessors">service providers</Link> for data handling and safeguards. Hosting locations, recovery objectives and deployment-specific guarantees should be confirmed for your requirements. No exactly-once, zero-data-loss or uptime guarantee is implied.</p>
      <p>Check <Link href="/status">service status</Link> for incidents and maintenance, and <Link href="/docs">documentation and SDK examples</Link> for integration guidance.</p>
    </section>
  </AcquisitionPage>;
}
