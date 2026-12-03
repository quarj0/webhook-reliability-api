import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";

import { LegalSection, LegalShell } from "@/components/legal-shell";

export const metadata: Metadata = publicMetadata(
  "Billing and Refund Policy",
  "Prepaid Team and Flex pricing, usage measurement, payment verification, refunds, billing disputes and workspace allowances at Hookstride.",
  "/billing-policy",
);

export default function BillingPolicyPage() {
  return (
    <LegalShell
      title="Billing and Refund Policy"
      lastUpdated="3 December 2026"
      intro="How prepaid access, event credits, usage, payment verification and refunds work."
    >
      <p>
        This policy applies to purchases and usage-based charges for Hookstride
        projects. It supplements our{" "}
        <Link href="/terms" className="underline">
          Terms of Service
        </Link>
        . The active project's checkout displays the authoritative plan price,
        currency, and entitlement before you authorize a payment.
      </p>
      <LegalSection title="1. Available plans">
        <ul>
          <li>
            <strong>Free:</strong> a no-charge event allowance per workspace,
            resetting each calendar month. The current allowance and resource
            limits are shown in the applicable plan and workspace settings.
          </li>
          <li>
            <strong>Team:</strong> a prepaid 30-day access period with a
            fixed event allowance per workspace per paid period, subject to
            the purchased entitlement. Includes paid workspace features and
            applicable resource and retention limits.
          </li>
          <li>
            <strong>Flex:</strong> prepaid blocks of event credits in the
            quantity shown at checkout. Unused credits carry forward while your
            eligible Flex account remains active and are consumed when a new
            event is accepted or a replay is chargeable. The workspace shares
            its credits across projects and includes paid workspace features
            and applicable resource and retention limits.
          </li>
        </ul>
        <p>
          The standard revised offers are 50,000 event units per calendar
          month on Free, GHS 199 for 250,000 event units per Team paid
          30-day period, and GHS 30 for a bundle of 25,000 Flex credits.
          Current prices, event allowances, project and integration limits,
          and available notification offers are determined by the applicable
          plan catalog and workspace entitlement. See the plan offer and
          verified checkout for current amounts and quantities. Changes to
          future offers do not alter the terms of a completed purchase.
        </p>
      </LegalSection>
      <LegalSection title="2. Prepaid access and renewal">
        <p>
          Paid plans are prepaid. Team provides one allowance for each paid
          30-day period beginning after verified activation. Unused units expire
          at the end of that period; calendar months do not reset Team usage
          for purchases governed by the paid-period allowance. Existing Team
          purchases retain the allowance window promised when purchased,
          including calendar-month resets where applicable. Early extensions
          and automatic renewals of legacy passes retain their existing
          allowance contract; a new manual purchase after expiry may use the
          current terms. A change to future
          purchase terms does not shorten or refill an existing paid period.
          An early verified renewal queues the next period without refilling the
          current one. Flex credits carry forward until used while eligible.
          Team access may revert to Free or an eligible Flex entitlement at expiry.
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
          A pending checkout is not a successful payment. Payment success or
          failure is determined from verified processor information. If the
          processor has not resolved a transaction, its outcome remains
          unconfirmed and no entitlement is added on that basis. Changing between
          paid plans may be limited while a prepaid Team period remains active
          or Flex credits remain unused.
        </p>
      </LegalSection>
      <LegalSection title="3. What counts as a billable event?">
        <p>
          Each newly accepted event consumes one applicable unit. An event
          rejected before acceptance does not create a successful submission.
          Retrying an already accepted webhook automatically is not counted as a
          new event. A repeated request with the same valid idempotency key and
          unchanged content returns the original event without consuming an
          additional accepted-event unit.
        </p>
        <p>
          A manual replay consumes one new event unit. Outbound fan-out consumes
          one unit per destination and is rejected in full if the applicable
          allowance is insufficient. For the incoming gateway, one distinct
          accepted upstream notification is counted once, even if multiple or
          no destinations match. The workspace allowance is shared across
          projects; project usage views report the remaining workspace balance.
          New intake stops when the applicable quota or credits are exhausted.
          If both Team and eligible Flex entitlements are active, Team units
          are used before Flex credits.
        </p>
      </LegalSection>
      <LegalSection title="4. Workspace allowances and project payment records">
        <p>
          Payment records, verification and refunds remain tied to the purchasing
          project. A payment for one project cannot be verified against another.
          Active plan allowances and eligible Flex credit balances are
          available across projects in the same workspace; credits are not
          transferable to another workspace. Owners should select the correct
          purchasing project before checkout.
        </p>
      </LegalSection>
      <LegalSection title="Notification allowances and prepaid credits">
        <p>
          Where enabled, operational alerts have separate notification
          allowances and limits. Extra notification credits are a distinct,
          one-time prepaid purchase, shared within the purchasing workspace.
          They do not increase event intake limits, renew a Team period or
          replace Flex event credits. Paid notification usage requires explicit
          opt-in and is subject to the available balance and applicable project
          and workspace limits. The verified checkout displays the quantity,
          price and currency before payment.
        </p>
        <p>
          Notification availability and supported channels depend on the
          deployment and project settings. Delivery to a customer-selected
          channel is not guaranteed. Credits are added only after verified
          payment. Refunds or reversals may adjust the remaining balance;
          contact support for unused-purchase eligibility and reconciliation.
        </p>
      </LegalSection>
      <LegalSection title="5. Payment processing">
        <p>
          Supported direct checkout payments are handled through
          <strong> Paystack</strong>. Your checkout may be subject to additional
          terms and payment-method rules imposed by Paystack, your card issuer,
          mobile-money provider or bank. Hookstride keeps payment references,
          plan information, amount, currency and payment status for
          reconciliation and accounting; payment instrument details are handled
          by the processor.
        </p>
        <p>
          We do not treat a redirect, an unverified callback or a screenshot as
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
          You may request a refund of an unused prepaid Team or Flex purchase within
          <strong> 14 calendar days</strong> after a confirmed payment. The
          standard eligibility conditions are:
        </p>
        <ul>
          <li>
            The transaction belongs to your workspace project and was
            successfully verified.
          </li>
          <li>
            For Team, the purchased entitlement has not been used to accept
            events since activation.
          </li>
          <li>
            For Flex, the credits from that purchase remain unused and have not
            been spent on accepted or replayed events.
          </li>
          <li>
            The purchase is not associated with fraud, abusive use, or a
            previously settled chargeback.
          </li>
        </ul>
        <p>
          Notification credit refund requests are reviewed by support based on
          the applicable purchase terms, usage and mandatory legal rights.
          The standard Team and Flex eligibility window does not establish
          a separate notification credit refund commitment.
        </p>
        <p>
          We review unused-purchase requests against usage and processor
          records. Partial use, technical service incidents, and purchases older
          than 14 days are assessed individually, in addition to any mandatory
          legal rights. Verified duplicate charges, incorrect charges, and
          refunds required by law will be corrected independently of the
          standard unused-purchase conditions. A refund request is not automatic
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
          accordance with applicable law and the transaction terms; we do not
          subtract fees where prohibited. When a prepaid payment is reversed,
          the associated access or unspent credits may be adjusted or revoked.
        </p>
      </LegalSection>
      <LegalSection title="8. Disputes and chargebacks">
        <p>
          If you believe a charge is incorrect, contact billing support first so
          that we can review payment and project records. You retain any
          non-waivable rights to seek redress through your payment provider or
          relevant authority. Chargebacks and reversed payments may lead to
          temporary restrictions on the affected paid entitlement while the
          payment status is investigated. We will not treat a valid exercise of
          statutory rights as prohibited conduct.
        </p>
      </LegalSection>
      <LegalSection title="9. Taxes, currencies and pricing changes">
        <p>
          USD and EUR prices may be shown as estimated equivalents of GHS
          prices. Checkout charges GHS for the published plans; your bank or
          card issuer sets the actual conversion rate and may add fees.
          Reference estimates do not lock an exchange rate. Prices at checkout
          are shown in the payment currency supported for the relevant checkout,
          currently Ghanaian cedis for the standard catalog. Currency
          conversion, foreign-exchange charges and card-issuer fees may be
          applied by external providers. You are responsible for taxes
          applicable to your organization, except those Hookstride must collect
          or remit under law. Material changes to future plan prices do not
          change a completed prepaid purchase.
        </p>
      </LegalSection>
      <LegalSection title="10. Service failure and expiry">
        <p>
          Transient delivery failures caused by an unavailable receiver, invalid
          signing setup, an unauthorized destination or a third-party outage do
          not automatically create a refund entitlement; these are part of
          asynchronous webhook operation. If a substantial failure is
          attributable to Hookstride, contact support with event IDs and dates
          so we can investigate appropriate remedies under these Terms and
          applicable law.
        </p>
        <p>
          Team periods expire unless renewed by a new verified purchase. Flex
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
