import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";

import { LegalSection, LegalShell } from "@/components/legal-shell";

export const metadata: Metadata = publicMetadata(
  "Service Providers and Subprocessors",
  "The categories of services that may process personal data for Hookstride and how to request further details.",
  "/subprocessors",
);

export default function SubprocessorsPage() {
  return (
    <LegalShell
      title="Service Providers and Subprocessors"
      intro="How third-party processing supports Hookstride, and who receives information."
      lastUpdated="25 December 2026"
    >
      <p>
        We use service providers where necessary to operate Hookstride. Their
        role depends on the feature you use and the information involved. Not
        every provider is a subprocessor: for example, a payment service or
        sign-in provider may independently control information you submit
        directly to it.
      </p>
      <LegalSection title="1. Categories of service providers">
        <ul>
          <li>
            <strong>Hosting, storage and network security:</strong> operating
            and protecting the website, API and webhook delivery service.
          </li>
          <li>
            <strong>Transactional communications:</strong> delivering
            verification, account-security and support messages.
          </li>
          <li>
            <strong>Payment processing:</strong> completing checkout, verifying
            transactions and handling payment disputes or refunds.
          </li>
          <li>
            <strong>Optional sign-in services:</strong> authenticating users who
            choose an external identity provider.
          </li>
          <li>
            <strong>Customer support:</strong> processing requests and
            responding to service or account enquiries.
          </li>
          <li><strong>Automated support inference:</strong> generating or summarizing responses using selected support messages and reference material.</li>
        </ul>
        <p>
          The relevant providers and data involved can differ by feature and
          environment. Organizations needing verified provider identities,
          processing locations or contractual details can contact privacy
          support before submitting regulated data.
        </p>
      </LegalSection>
      <LegalSection title="2. Customer-selected senders and destinations">
        <p>
          Customers choose where their own webhooks originate and where
          Hookstride delivers them. Those external applications and receiving
          endpoints are not automatically Hookstride subprocessors. Customers
          remain responsible for lawful disclosure and recipient security.
          This also applies to customer-selected operational alert channels,
          such as Slack or custom webhook receivers selected by the customer. Those
          services receive the information needed for the selected alert and
          may process it under their own terms.
        </p>
      </LegalSection>
      <LegalSection title="3. Data and international processing">
        <p>
          Depending on their function, providers may process account contact
          details, network/security information, event contents, delivery
          metadata, payment references or support correspondence. Processing and
          access may occur across borders. We limit disclosures to the relevant
          purpose and apply required contractual and transfer safeguards where
          applicable; no specific data-residency location is promised.
        </p>
        <p>
          See our{" "}
          <Link href="/privacy" className="underline">
            Privacy Policy
          </Link>{" "}
          and{" "}
          <Link href="/data-processing" className="underline">
            Data Processing Addendum
          </Link>{" "}
          for details about processing roles, retention and customer rights.
        </p>
      </LegalSection>
      <LegalSection title="4. Changes and requests">
        <p>
          We may change service providers as the service evolves. We will
          communicate material processing changes where required by law or
          agreement. To request an up-to-date provider list or raise a
          data-protection concern,{" "}
          <Link
            href="/support?topic=privacy#send-message"
            className="underline"
          >
            contact privacy support
          </Link>
          . Please do not send secrets or webhook payloads in the request.
        </p>
      </LegalSection>
    </LegalShell>
  );
}
