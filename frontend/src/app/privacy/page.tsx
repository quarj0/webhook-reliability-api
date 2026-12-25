import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";

import {
  LegalOperatorDetails,
  LegalSection,
  LegalShell,
} from "@/components/legal-shell";

export const metadata: Metadata = publicMetadata(
  "Privacy Policy",
  "How Hookstride collects, uses, shares, retains and protects account, billing, technical and webhook information, and how to exercise privacy rights.",
  "/privacy",
);

export default function PrivacyPage() {
  return (
    <LegalShell
      title="Privacy Policy"
      lastUpdated="25 December 2026"
      intro="How we handle account information, usage records and personal data associated with webhook delivery."
    >
      <p>
        This Privacy Policy explains how information is processed when you visit
        Hookstride, register an account, use the developer console or API,
        contact support, or receive webhook services. It covers information
        Hookstride processes for its own operation and explains the separate
        roles involved when our customers send personal data in webhook
        payloads.
      </p>
      <LegalSection title="1. Who is responsible for this information?">
        <LegalOperatorDetails />
        <p>
          For account registration, security, billing, website operation and
          support, the Hookstride operator generally determines the purposes of
          processing. For personal data that a customer chooses to submit in
          event payloads or destination configuration, the customer determines
          the purpose and permitted recipients, and Hookstride generally
          processes the content on that customer's instructions. The{" "}
          <Link href="/data-processing" className="underline">
            Data Processing Addendum
          </Link>{" "}
          describes that service-provider role.
        </p>
      </LegalSection>
      <LegalSection title="2. Information we receive">
        <p>Depending on how you use the Services, we may process:</p>
        <ul>
          <li>
            <strong>Account and organization:</strong> names, email addresses,
            account verification history, workspace/project names, invited
            members, role assignments, preferences and support correspondence.
          </li>
          <li>
            <strong>Authentication and security:</strong> one-time sign-in
            challenges, MFA enrollment state, recovery-code verification
            records, encrypted session material, credential hashes, audit
            entries, access timestamps, IP addresses and suspected-abuse
            diagnostics.
          </li>
          <li>
            <strong>Integration configuration:</strong> destination URLs,
            incoming provider/source identifiers, project keys and
            signing-secret records, event routing rules, reference mappings and
            webhook settings, and optional notification channel configuration.
          </li>
          <li>
            <strong>Portal configuration:</strong> customer-provided brand names,
            logos, accent colors and customer-owned hostnames, together with
            ownership-verification and operational DNS/TLS records, when a
            customer configures its portal.
          </li>
          <li>
            <strong>Support:</strong> conversation messages, account or project
            identifiers and diagnostic information supplied to resolve a request.
          </li>
          <li>
            <strong>Customer event content:</strong> event types, IDs, payloads,
            delivery timestamps, destination responses (which may contain short
            response previews), retry outcomes and inbound provider
            notifications. Operational alerts may also include event or
            destination identifiers, delivery status and notification activity
            needed to report failures and recoveries.
          </li>
          <li>
            <strong>Billing:</strong> selected plan, project, payment reference,
            amount, currency, event and notification credit balances, verification result, and
            transaction status. The payment processor handles checkout
            credentials and applicable payment instruments on its own systems.
            If you opt into Team renewal, Hookstride retains the encrypted
            reusable authorization, checkout email and consent details needed
            to process future renewals; we do not store full card numbers.
          </li>
          <li>
            <strong>Technical information:</strong> device/browser information,
            requested URLs, errors, security logs, and network identifiers
            needed to run and protect the Services.
          </li>
        </ul>
        <p>
          We do not require identity-document photos, biometric data, medical
          information, or payment card numbers to deliver ordinary webhooks.
          Customers should avoid including them in event payloads unless
          expressly agreed and legally authorized.
        </p>
      </LegalSection>
      <LegalSection title="3. Sources of information">
        <p>When automated support generates or summarizes a response, selected support messages and reference material may be processed by a configured inference provider. Do not enter passwords, one-time codes, API keys, signing secrets or live event payloads into support chat. Authorized staff may review information needed to handle a support request.</p>
        <p>
          We receive information directly when you sign up, configure a project,
          submit a webhook, pay, or contact support; from authorized workspace
          administrators who invite you; from configured sending applications or
          third-party providers; and automatically from browsers, servers and
          security systems as needed to operate the service. If you choose an
          external sign-in provider, we may receive identity information from
          that provider to authenticate your session.
        </p>
      </LegalSection>
      <LegalSection title="4. Purposes and lawful grounds">
        <p>
          We use information to provide contracted services, authenticate users,
          manage team permissions, deliver and troubleshoot webhooks, meter
          usage, reconcile payments, answer requests, maintain technical
          security, prevent abuse, and meet legal and accounting obligations.
          Depending on the data and governing law, processing is based on
          contract performance, legal obligation, legitimate operational
          interests, or consent where required. Where consent is relied upon,
          you may withdraw it without affecting processing already lawfully
          performed.
        </p>
        <p>
          We do not sell customer event payloads or use them to build
          advertising profiles. We do not use submitted webhook content to train
          general-purpose AI models as part of the current Services.
        </p>
      </LegalSection>
      <LegalSection title="5. Customer-controlled webhook data">
        <p>
          Customers decide which events to submit, the personal information
          included, which destinations receive events, and the lawful grounds
          for those disclosures. A submitted event may be delivered more than
          once, retried, or logged as part of an error investigation. Your
          destination may independently store the data after receipt; its
          handling is governed by the receiving party's own rules.
        </p>
        <p>
          If your information appears in an event sent by a customer and you
          want to exercise a privacy right, contact the customer controlling the
          source application first. Hookstride will assist the customer, or
          respond directly when the law requires and we can verify the request.
        </p>
      </LegalSection>
      <LegalSection title="6. Who may receive information?">
        <p>
          Information may be shared with service providers supporting hosting,
          network security, database/storage, email delivery, payment
          processing, identity sign-in and customer support; with receiving
          webhook destinations selected by the customer; with workspace
          administrators subject to their role; and with authorities where
          legally required. We restrict provider access to purposes related to
          running the service and apply appropriate contractual and security
          controls where applicable.
        </p>
        <p>
          Our{" "}
          <Link href="/subprocessors" className="underline">
            Service Providers and Subprocessors
          </Link>{" "}
          page explains the categories of recipients and how to request verified
          provider details. Payment and sign-in services you choose may also
          have their own privacy policies.
        </p>
      </LegalSection>
      <LegalSection title="7. International data processing">
        <p>
          Service operations and third-party providers may involve storing or
          accessing information outside your country. Where applicable law
          restricts international transfers of personal data, the relevant
          parties must apply the safeguards required by that law, taking account
          of the transfer, provider, and processing purpose. We do not claim all
          information is kept exclusively in Ghana or that all transfers use a
          particular legal mechanism without a verified provider arrangement.
        </p>
        <p>
          Organizations with specific data residency requirements should contact
          us before sending regulated personal data and should not assume a
          selectable hosting region is available.
        </p>
      </LegalSection>
      <LegalSection title="8. Security safeguards">
        <p>
          Security measures used by Hookstride include HTTPS where configured,
          authenticated project access, restrictions on privileged operations,
          MFA-supported account protection, API credential controls, incoming
          provider verification, and restricted outgoing connectivity for
          applicable backend environments. Certain incoming source secrets are
          encrypted at rest; other service credentials are managed under their
          own storage and authorization controls.
        </p>
        <p>
          No technology eliminates all risk. You are responsible for securing
          your API keys and receiving systems, minimizing payload contents,
          verifying webhook signatures, and responding appropriately to exposed
          credentials. Report suspected vulnerabilities through
          <Link href="/security-policy" className="underline">
            Security and Vulnerability Reporting
          </Link>
          .
        </p>
      </LegalSection>
      <LegalSection title="9. Retention and deletion">
        <p>
          <strong>Webhook event history:</strong> retention follows the applicable
          plan and purchase terms. Standard history windows are 7 days on Free,
          30 days on Flex and 90 days on Team. Custom offers configurable
          retention of 7–90 days, with extensions through 360 days under its
          order. Shorter agreed retention and existing purchase terms continue
          to apply. Scheduled pruning removes eligible terminal records; these
          windows are not exact physical deletion deadlines. Pending and
          in-flight events may be retained while processing, investigation or
          recovery remains necessary.
        </p>
        <p>
          <strong>Incoming gateway:</strong> inbound payload records are
          generally eligible for the event retention window after their linked
          deliveries have been removed. Minimal payload-free deduplication
          receipts can be retained longer (currently a 365-day default) to
          prevent an old provider notification being treated as new after
          content cleanup.
        </p>
        <p>
          <strong>Other records:</strong> account, security and billing records
          may be held while a workspace is active or for reasonable legal,
          accounting, antifraud, incident-response or dispute purposes. Support
          messages, technical logs, caches and backups have operational
          schedules that may differ from webhook history. Where immediate
          deletion cannot be completed in backups or protected records, access
          is restricted and deletion follows the applicable lifecycle.
          Confirmed account deletion requests initiate a
          deletion process that revokes access and removes eligible personal
          and workspace data. Shared workspaces and records required for
          accounting, disputes, fraud prevention or legal obligations may be
          retained as appropriate. Recovery procedures must respect completed
          deletion requests before restored data is returned to service.
        </p>
        <p>
          Customers should maintain their own application archives. Hookstride
          is not intended as the primary long-term storage system for business
          events.
        </p>
      </LegalSection>
      <LegalSection title="10. Cookies and local storage">
        <p>
          The website uses necessary session and MFA-related cookies to
          authenticate and secure logins, and local browser storage to remember
          cookie notice acknowledgement. The website follows your device’s
          appearance setting rather than storing a separate theme preference.
          Temporary session storage also supports checkout return handling and support conversation continuity.
          We do not currently set
          first-party advertising or cross-site behavioral tracking cookies as
          part of this website. See the{" "}
          <Link href="/cookies" className="underline">
            Cookie and Storage Policy
          </Link>{" "}
          for purposes, approximate lifetimes and browser controls.
        </p>
      </LegalSection>
      <LegalSection title="11. Your privacy rights">
        <p>
          Subject to the law applicable to your information, you may request
          access, correction, deletion, restriction, or information about our
          processing; object to certain uses; or withdraw consent where consent
          is the basis. You may also seek appropriate remedies or complain to
          the competent supervisory authority. Under Ghana's Data Protection
          Act, 2012 (Act 843), rights include being informed and requesting
          access or rectification in the circumstances provided by the Act.
        </p>
        <p>
          To make a request, select{" "}
          <Link
            href="/support?topic=privacy#send-message"
            className="underline"
          >
            Privacy and data requests
          </Link>{" "}
          in our support form, describe the account or project involved and the
          action requested, and use an email address you control. We may verify
          identity or authority and ask for additional information before
          releasing or deleting records. We will respond within the period
          required by applicable law.
        </p>
        <p>
          In Ghana, you may also contact the
          <a
            className="underline"
            href="https://dpc.gov.gh"
            rel="noopener noreferrer"
            target="_blank"
          >
            {" "}
            Data Protection Commission
          </a>{" "}
          if you believe your data-protection rights have been infringed.
        </p>
      </LegalSection>
      <LegalSection title="12. Children">
        <p>
          Hookstride is designed for users aged 18 and over, and we do not
          intentionally offer accounts to children. Customers must not send
          children's personal information through the Services unless
          appropriately authorized, lawful, and subject to additional measures
          agreed with us where required.
        </p>
      </LegalSection>
      <LegalSection title="13. Incidents and legal disclosures">
        <p>
          We investigate reasonably suspected misuse or unauthorized access and
          may take proportionate steps to contain incidents. Where notification
          to a customer, individual, or regulator is legally required, we will
          provide it as required by applicable law and the relevant agreement.
          We may preserve or disclose records to respond to enforceable legal
          requests, protect users, or establish and defend legal claims.
        </p>
      </LegalSection>
      <LegalSection title="14. Updates to this policy">
        <p>
          We may revise this policy when our services, processors, retention
          practices, or legal obligations change. Material changes will be
          reflected by an updated date and appropriate notice where required.
          Prior versions can be requested through support when available in our
          records.
        </p>
      </LegalSection>
    </LegalShell>
  );
}
