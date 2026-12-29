import type { Metadata } from "next";
import Link from "next/link";

import { LegalSection, LegalShell } from "@/components/legal-shell";
import { publicMetadata } from "@/lib/public-metadata";
import { PAYLOAD_CREDIT_BANDS } from "@/lib/billing-catalog";

export const metadata: Metadata = publicMetadata(
  "Billing and Refund Policy",
  "Prepaid Flex, Team, and Custom credit billing, 64 KiB payload metering, 24-hour hold buffers, payment verification, refunds, and workspace allowances at Hookstride.",
  "/billing-policy",
);

export default function BillingPolicyPage() {
  return (
    <LegalShell
      title="Billing and Refund Policy"
      lastUpdated="25 December 2026"
      intro="How prepaid access, payload credits, 24-hour hold buffers, payment verification, and refunds work."
    >
      <p>
        This policy applies to purchases and credit-based usage for Hookstride
        projects. It supplements our{" "}
        <Link href="/terms" className="underline">
          Terms of Service
        </Link>
        . Checkout for the active project displays the authoritative plan price,
        currency, and entitlement before you authorize payment.
      </p>
      <LegalSection title="1. Available plans">
        <ul>
          <li>
            <strong>Free:</strong> a no-charge monthly allowance of credits per workspace, resetting each calendar month.
          </li>
          <li>
            <strong>Flex:</strong> prepaid credit packs shared across projects
            in a workspace. Unused active credits carry forward while eligible
            and are consumed when new payloads are accepted or chargeable
            replays run.
          </li>
          <li>
            <strong>Team:</strong> prepaid access for a 30-day period with a
            base allowance and graduated marginal bands above that threshold.
            Unused period allowance does not carry into the next period.
          </li>
          <li>
            <strong>Custom:</strong> agreed monthly credit allowances with configurable project counts,
            retention windows, and delivery rate ceilings. Under standard Custom
            terms, unused included allowance expires at the end of each billing period.
          </li>
        </ul>
        <p>
          Incoming source connections carry no commercial count cap or
          per-source fee on any plan. Each may use one unfiltered default
          forwarding path to an existing destination. Additional custom routing
          rules remain subject to applicable plan limits; accepted traffic,
          payload, verification and abuse controls remain in effect.
        </p>
        <p>
          See{" "}
          <Link href="/pricing" className="underline">
            Pricing
          </Link>{" "}
          for current plan offers, credit packages, and features. Your workspace entitlement determines which offers are available. Calculator totals are estimates. Checkout shows the final price, currency, applicable taxes and purchase terms. Any applicable
          taxes, processor charges, or price changes are shown before payment
          where required. Future offer changes do not alter the terms of completed purchases.
        </p>
      </LegalSection>
      <LegalSection title="2. Prepaid access and renewal">
        <p>
          Paid plans are prepaid. Team provides one base allowance for each paid
          30-day period beginning after verified activation, plus any agreed
          marginal band usage. Unused period allowances expire at the end of
          that period; calendar months do not reset Team usage for purchases
          governed by the paid-period allowance. Existing Team purchases retain
          the allowance window promised when purchased, including
          calendar-month resets where applicable. Early extensions and automatic
          renewals of legacy passes retain their existing allowance contract; a
          new manual purchase after expiry may use current terms. An early
          verified renewal queues the next period without refilling the current
          one. Only unused active Flex prepaid pack credits carry forward while
          eligible under standard plans. Separately purchased eligible Flex credits
          retain their original terms if the workspace has Team or Custom access.
          Team access
          may revert to Free or an eligible Flex entitlement at expiry.
        </p>
        <p>
          Team automatic renewal is optional and off by default. With explicit
          consent and a reusable card authorization, Paystack may charge the
          agreed settlement amount at the end of prepaid access for another 30
          days. Cancel future renewals in Billing at any time; a charge already
          in progress may still complete. A confirmed failure disables future
          automatic attempts, and a price change requires new consent. Mobile
          money and non-reusable cards require manual renewal.
        </p>
        <p>
          Custom allowances, renewal and expiry follow the applicable order and
          confirmed payment terms. Standard Custom included monthly allowances
          do not accumulate across billing periods. Existing purchases and
          specifically agreed written terms remain unchanged.
        </p>
        <p>
          A pending checkout is not a successful payment. Payment success or
          failure is determined from verified processor information. If the
          processor has not resolved a transaction, its outcome remains
          unconfirmed and no entitlement is added on that basis. Changing between
          paid plans may be limited while a prepaid Team period remains active
          or Flex credits remain unused.
        </p>
      </LegalSection>
      <LegalSection title="3. How credits are metered and buffered">
        <p>
          For purchases under payload-based credit terms, each accepted payload is metered at <strong>1 credit per started 64 KiB</strong>{" "}
          of uncompressed data (minimum 1 credit, maximum 256 KiB / 4 credits per payload). Older event-based purchases retain their original metering terms. Outbound fan-out charges per accepted destination; for
          the incoming gateway, one distinct accepted upstream notification is
          charged once regardless of how many destinations match. A payload
          rejected before acceptance does not consume credits.
        </p>
        <p>
          Under those payload-based terms, larger events may use more than one
          credit because each started block of data is counted. Lossless storage
          compression does not reduce the billed byte length. The following
          ranges apply only to purchases governed by those terms.
        </p>
        <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {PAYLOAD_CREDIT_BANDS.map(({ range, credits }) => (
            <div key={range} className="min-w-0 rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2">
              <dt className="font-mono text-xs text-zinc-400">{range}</dt>
              <dd className="text-sm font-semibold text-zinc-100">{credits} {credits === 1 ? "credit" : "credits"}</dd>
            </div>
          ))}
        </dl>
        <p>
          For example, a 100 KiB outbound payload accepted for three
          destinations uses six credits under these payload-based terms.
        </p>
        <p>
          Automatic retries, automatic recovery replays, and valid idempotent
          duplicates do not consume extra credits. Manual replays follow
          ordinary admission metering. Workspace allowances are shared across
          projects; if both Team and eligible Flex entitlements are active, Team
          credits are consumed before Flex credits.
        </p>
        <p>
          When credits are exhausted, already-funded deliveries continue.
          Under credit-buffering terms, eligible new events can be held for up to <strong>24 hours</strong>{" "}
          (<code>202</code> held) and can be released when sufficient credits become available before expiry. A held receipt is not a delivery confirmation; expired
          holds are neither delivered nor charged. Overflow beyond buffer
          capacity returns a retryable response rather than billing surprise
          postpaid overages.
        </p>
      </LegalSection>
      <LegalSection title="4. Workspace allowances and project payment records">
        <p>
          Payment records, verification, and refunds remain tied to the
          purchasing project. A payment for one project cannot be verified
          against another. Active plan allowances and eligible Flex credit
          balances are available across projects in the same workspace; credits
          are not transferable to another workspace. Owners should select the
          correct purchasing project before checkout.
        </p>
      </LegalSection>
      <LegalSection title="Notification allowances and prepaid credits">
        <p>
          Operational alerts have separate notification
          allowances and limits. Extra notification credits are a distinct,
          one-time prepaid purchase shared within the purchasing workspace.
          They do not increase credit intake limits, renew a Team period, or
          replace Flex credits. Paid notification usage requires explicit opt-in
          and is subject to the available balance and applicable project and
          workspace limits. Verified checkout displays the quantity, price, and
          currency before payment.
        </p>
        <p>
          Notification channels follow the applicable plan and project settings. Delivery to a customer-selected channel is not
          guaranteed. Credits are added only after verified payment. Refunds or
          reversals may adjust the remaining balance; contact support for
          unused-purchase eligibility and reconciliation.
        </p>
      </LegalSection>
      <LegalSection title="Customer-owned portal domains">
        <p>Portal domain registration and renewal remain the customer's responsibility. Paid portal hosting charges, when applicable, are disclosed before purchase and are distinct from event credits.</p>
      </LegalSection>
      <LegalSection title="5. Payment processing">
        <p>
          Supported direct checkout payments are handled through{" "}
          <strong>Paystack</strong>. Your checkout may be subject to additional
          terms and payment-method rules imposed by Paystack, your card issuer,
          mobile-money provider, or bank. Hookstride keeps payment references,
          plan information, amount, currency, and payment status for
          reconciliation and accounting; payment instrument details are handled
          by the processor.
        </p>
        <p>
          We do not treat a redirect, an unverified callback, or a screenshot as
          proof that a charge succeeded. Failed or pending transactions do not
          activate access until verified. If money has been debited but your
          entitlement is not active, contact{" "}
          <Link
            href="/support?topic=billing#send-message"
            className="underline"
          >
            billing support
          </Link>{" "}
          with the transaction reference and project name—never your PIN or full
          card information.
        </p>
      </LegalSection>
      <LegalSection title="6. Refund eligibility">
        <p>
          You may request a refund of an unused prepaid Team or Flex purchase
          within <strong>14 calendar days</strong> after a confirmed payment.
          Standard eligibility conditions are:
        </p>
        <ul>
          <li>
            The transaction belongs to your workspace project and was
            successfully verified.
          </li>
          <li>
            For Team, the purchased entitlement has not been used to accept
            payloads since activation.
          </li>
          <li>
            For Flex, the credits from that purchase remain unused and have not
            been spent on accepted or chargeable replayed payloads.
          </li>
          <li>
            The purchase is not associated with fraud, abusive use, or a
            previously settled chargeback.
          </li>
        </ul>
        <p>
          Custom purchase refund and cancellation terms follow the applicable written order, without limiting mandatory legal rights.
        </p>
        <p>
          Notification credit refund requests are reviewed by support based on
          applicable purchase terms, usage, and mandatory legal rights. The
          standard Team and Flex eligibility window does not establish a
          separate notification credit refund commitment.
        </p>
        <p>
          We review unused-purchase requests against usage and processor
          records. Partial use, technical service incidents, and purchases older
          than 14 days are assessed individually, in addition to any mandatory
          legal rights. Verified duplicate charges, incorrect charges, and
          refunds required by law will be corrected independently of standard
          unused-purchase conditions. A refund request is not automatic
          cancellation of an active charge or a promise of approval.
        </p>
      </LegalSection>
      <LegalSection title="7. How to request a refund">
        <p>
          Open{" "}
          <Link
            href="/support?topic=billing#send-message"
            className="underline"
          >
            Billing Support
          </Link>{" "}
          and provide your verified account email, workspace/project name,
          payment reference, payment date, and the reason for the request.
          Please do not share card numbers, account passwords, banking PINs,
          verification codes, or API secrets. We may request additional evidence
          of ownership before processing a refund.
        </p>
        <p>
          Approved refunds are sent through the original processor or a
          permitted alternative where necessary. Payment-provider settlement and
          bank times vary. Any non-refundable processor fees are handled in
          accordance with applicable law and transaction terms; we do not
          subtract fees where prohibited. When a prepaid payment is reversed,
          associated access or unspent credits may be adjusted or revoked.
        </p>
      </LegalSection>
      <LegalSection title="8. Disputes and chargebacks">
        <p>
          If you believe a charge is incorrect, contact billing support first so
          we can review payment and project records. You retain any
          non-waivable rights to seek redress through your payment provider or
          relevant authority. Chargebacks and reversed payments may lead to
          temporary restrictions on the affected paid entitlement while payment
          status is investigated. We will not treat a valid exercise of
          statutory rights as prohibited conduct.
        </p>
      </LegalSection>
      <LegalSection title="9. Taxes, currencies and pricing changes">
        <p>
          Standard checkout charges are settled in Ghanaian cedis (GHS),
          regardless of the currency shown on the pricing page. The GHS amount
          at checkout is the amount Hookstride charges. Your bank or payment
          provider may apply its own conversion rate and foreign exchange fees.
          You are responsible for taxes applicable to your organization, except
          those Hookstride must collect or remit under law. Material changes to
          future plan prices do not change a completed prepaid purchase.
        </p>
      </LegalSection>
      <LegalSection title="10. Service failure and expiry">
        <p>
          Transient delivery failures caused by an unavailable receiver, invalid
          signing setup, an unauthorized destination, or a third-party outage do
          not automatically create a refund entitlement; these are part of
          asynchronous webhook operation. If a substantial failure is
          attributable to Hookstride, contact support with event IDs and dates
          so we can investigate appropriate remedies under these Terms and
          applicable law.
        </p>
        <p>
          Team and Custom access expires according to the paid period or applicable order unless renewed by a verified purchase. Flex
          credits remain available while the relevant eligible account and Flex
          plan remain active, subject to lawful suspension, closure, disputes,
          and any specific written contract. Account deletion is not a
          substitute for requesting an eligible refund.
        </p>
      </LegalSection>
      <LegalSection title="11. Changes to this policy">
        <p>
          We may change this policy for new purchases by publishing an updated
          date and giving notice when legally required. Terms accepted for a
          completed purchase and mandatory consumer protections continue to
          apply as required by law.
        </p>
      </LegalSection>
    </LegalShell>
  );
}