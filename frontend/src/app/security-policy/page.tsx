import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";

import { LegalSection, LegalShell } from "@/components/legal-shell";

export const metadata: Metadata = publicMetadata(
  "Security and Vulnerability Reporting",
  "Security responsibilities, credential practices, incident contact and responsible vulnerability reporting guidance for Hookstride.",
  "/security-policy",
);

export default function SecurityPolicyPage() {
  return (
    <LegalShell
      title="Security and Vulnerability Reporting"
      lastUpdated="3 December 2026"
      intro="How Hookstride protects its event service and how to report a suspected security concern."
    >
      <p>
        Security is a shared responsibility. Hookstride provides signed event
        delivery and access controls; customers remain responsible for their
        credentials, event sources, configured destinations and receiving
        applications. This page describes the current security approach and how
        to report a vulnerability responsibly.
      </p>
      <LegalSection title="1. Safeguards used by Hookstride">
        <ul>
          <li>
            Project-scoped authorization and controls for API keys and
            management tokens.
          </li>
          <li>
            Additional verification for privileged workspace and account
            actions.
          </li>
          <li>
            Signed outbound webhooks using a destination-specific secret and
            timestamp.
          </li>
          <li>
            Incoming signature verification (Early access) for Stripe, Paystack, GitHub and
            custom HMAC senders.
          </li>
          <li>
            Destination URL validation, rate limits and controls to restrict
            potentially unsafe outgoing requests, including supported custom
            notification destinations.
          </li>
          <li>
            Event-level audit history, retry tracking and operational monitoring
            appropriate to the deployment.
          </li>
        </ul>
        <p>
          These safeguards reduce risk but cannot guarantee perfect security,
          availability or prevention of every unauthorized act. Hookstride does
          not claim an independent certification, audit opinion or uptime SLA
          that has not been explicitly issued.
        </p>
      </LegalSection>
      <LegalSection title="2. What customers must secure">
        <p>
          Keep project API keys, notification channel credentials, receiving signing secrets, provider
          verification keys and MFA recovery codes out of public repositories,
          client-side applications and untrusted logs. Revoke or rotate exposed
          credentials promptly. Use HTTPS with certificate validation, validate
          raw signed webhook bodies and timestamps, authorize the event against
          your own tenant or user, and handle event IDs idempotently.
        </p>
        <p>
          Do not treat Hookstride delivery as a substitute for transaction
          authorization, independent backups, safety controls or regulatory
          assessment of your application.
        </p>
      </LegalSection>
      <LegalSection title="3. Report a vulnerability">
        <p>
          Submit a security report through
          <Link
            href="/support?topic=security#send-message"
            className="underline"
          >
            {" "}
            the security support form
          </Link>
          . Include the affected hostname or endpoint, a concise description,
          safe reproduction steps, the expected versus actual result, and a
          contact address we can use to follow up. Do not submit live API keys,
          recovery codes or another customer's personal information. You may
          share non-sensitive evidence after a response establishes an
          appropriate channel.
        </p>
      </LegalSection>
      <LegalSection title="4. Responsible research boundaries">
        <p>
          Do not use denial-of-service techniques, flood traffic, attack
          third-party infrastructure, bypass another user's authorization,
          exfiltrate data, or attempt to access personal information outside
          your own test account. Limit proof of a vulnerability to the minimum
          necessary and cease testing if you encounter private data. This policy
          does not authorize unlawful acts or guarantee immunity from legal
          action.
        </p>
      </LegalSection>
      <LegalSection title="5. Disclosure and response">
        <p>
          We aim to acknowledge actionable reports, assess their potential
          severity, and prioritize fixes based on impact and exploitability.
          Response and remediation times depend on circumstances; no guaranteed
          response time or monetary bug bounty is offered. Please coordinate
          public disclosure with us until reasonable remediation and customer
          protection measures are complete.
        </p>
      </LegalSection>
      <LegalSection title="6. Security incidents and privacy">
        <p>
          If you believe an account is compromised, revoke relevant credentials
          where possible and contact security support. Reports involving
          personal data are also handled under the
          <Link href="/privacy" className="underline">
            {" "}
            Privacy Policy
          </Link>{" "}
          and
          <Link href="/data-processing" className="underline">
            {" "}
            Data Processing Addendum
          </Link>
          . We notify affected parties and competent authorities where required
          by applicable law and relevant agreements.
        </p>
      </LegalSection>
    </LegalShell>
  );
}
