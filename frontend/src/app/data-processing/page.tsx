import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";

import { LegalSection, LegalShell } from "@/components/legal-shell";

export const metadata: Metadata = publicMetadata(
  "Data Processing Addendum",
  "The data processing terms applicable when Hookstride receives and delivers customer-controlled personal data in event payloads.",
  "/data-processing",
);

export default function DataProcessingPage() {
  return (
    <LegalShell
      title="Data Processing Addendum"
      lastUpdated="25 December 2026"
      intro="Responsibilities, safeguards and instructions for personal data carried through Hookstride."
    >
      <p>
        This Data Processing Addendum ("DPA") supplements the
        <Link href="/terms" className="underline">
          {" "}
          Terms of Service
        </Link>{" "}
        when Hookstride processes personal data in customer-controlled event
        payloads and related integration configuration on behalf of a customer.
        It forms part of the service agreement to the extent applicable
        data-protection law requires processor terms. A separately negotiated
        and signed DPA or order takes precedence where it expressly conflicts.
      </p>
      <LegalSection title="1. Parties and roles">
        <p>
          The customer using the Services determines why and to whom its
          application events are sent, and ordinarily acts as data controller or
          as a processor acting for another controller. The Hookstride
          contracting operator provides the transmission service and ordinarily
          acts as processor or subprocessor for customer-controlled personal
          data. These roles may be different for Hookstride's own account,
          security, billing and support records; those are covered by our{" "}
          <Link href="/privacy" className="underline">
            Privacy Policy
          </Link>
          .
        </p>
      </LegalSection>
      <LegalSection title="2. Scope, nature and duration">
        <p>
          The subject matter is the provision of authenticated event ingestion,
          temporary storage, signing, routing, delivery, retries, observability,
          support and deletion. Processing continues while the customer uses the
          Services and for any remaining lawful retention, recovery, or
          contractual purpose after closure, as described below. The customer
          controls the event types, recipient destinations, payload fields and
          instructions within the supported configuration.
        </p>
      </LegalSection>
      <LegalSection title="3. Categories of data and people">
        <p>
          Data may concern the customer's users, employees, contractors,
          customers, end users, or other people represented in an event.
          Depending on customer choices, data types can include identifiers,
          contact details, event metadata, transaction references, task or
          device identifiers, and JSON fields supplied by the customer. The
          service does not require sensitive categories, special personal data,
          payment-card details, government identity images or biometric
          information for normal operation. Customers must not submit such data
          unless they have a lawful basis and an agreed, supported processing
          arrangement.
        </p>
      </LegalSection>
      <LegalSection title="4. Documented instructions">
        <p>
          Hookstride will process customer-controlled personal data for the
          purpose of providing the Services according to these Terms, the
          authenticated API requests, configured endpoints, project settings,
          and other lawful written customer instructions. We will not
          independently use payload content for advertising or unrelated
          purposes. If an instruction appears unlawful or technically
          incompatible with the Services, we may decline it and explain the
          concern where permitted.
        </p>
        <p>
          The customer is responsible for lawful collection, consent or another
          valid legal ground, notices to data subjects, authorization to use
          receivers, accuracy, minimization and the instructions given to its
          own processors or downstream providers.
        </p>
      </LegalSection>
      <LegalSection title="5. Confidentiality and access">
        <p>
          We restrict access to personal information to people and service
          providers who need it for authorized operations, support, security or
          legal compliance, under appropriate confidentiality duties. Customers
          must manage their own workspace roles, credentials and access control.
          We do not grant one project access to another project's event history.
        </p>
      </LegalSection>
      <LegalSection title="6. Security measures">
        <p>
          Reasonable technical and organizational measures used by the Services
          include authenticated API access, project-scoped authorization, signed
          outbound deliveries, provider signature verification where supported,
          restrictions for privileged actions, credential handling controls,
          logging and rate limits, safe destination validation and egress
          isolation in configured backend environments.
        </p>
        <p>
          Encryption or hashing is applied to particular secrets and tokens as
          implemented; these terms do not imply that every event payload, log or
          destination secret is separately encrypted at the application layer.
          Customers must encrypt data in transit to their receivers, verify
          signatures, implement idempotency and control their own device/backend
          security.
        </p>
      </LegalSection>
      <LegalSection title="7. Subprocessors">
        <p>
          Customers authorize Hookstride to use the service-provider categories
          described in the
          <Link href="/subprocessors" className="underline">
            {" "}
            Service Providers and Subprocessors
          </Link>{" "}
          notice as needed to deliver the Services. A current list of named
          subprocessors and relevant processing details is available to
          authorized customers on request. We seek appropriate confidentiality,
          security and processing commitments from providers handling customer
          personal data. We will communicate material processing changes where
          required by law or agreement and accept documented data-protection
          concerns through privacy support.
        </p>
        <p>
          Where the customer has an express written requirement for advance
          notice, approval, or an objection period, that signed agreement
          governs. If an objection cannot be reasonably resolved, the parties
          may discuss termination of the affected processing, subject to any
          agreed conditions and applicable law.
        </p>
      </LegalSection>
      <LegalSection title="8. International transfers">
        <p>
          Transfers or remote access across national borders may occur depending
          on the hosting and processor arrangements. Each party will implement
          the transfer safeguards legally required for its role. If a particular
          legal framework calls for standard contractual clauses or other
          instruments, those must be completed separately where required;
          publishing this DPA does not itself execute a regulator-specific
          transfer instrument or establish a local data residency guarantee.
        </p>
      </LegalSection>
      <LegalSection title="9. Personal-data incidents">
        <p>
          We will investigate reasonably suspected incidents involving
          customer-controlled personal data and notify the affected customer
          without undue delay after confirming an incident that requires notice,
          consistent with applicable law and the applicable agreement. The
          notice will include information reasonably available about the nature,
          potential impact, containment, and recommended steps, with further
          updates as material facts are established.
        </p>
        <p>
          The customer remains responsible for determining whether and how to
          notify its own end users, data-protection authority or other parties,
          unless the law assigns that obligation differently. We may require
          independent identity verification before disclosing sensitive
          investigation details.
        </p>
      </LegalSection>
      <LegalSection title="10. Data subject requests and cooperation">
        <p>
          To the extent reasonably possible and technically available,
          Hookstride will assist the customer with requests to access, correct,
          restrict, delete or otherwise exercise applicable rights over customer
          event data, and with appropriate risk assessment or regulator
          enquiries. Customer administrators should provide the relevant project
          and event references through
          <Link
            href="/support?topic=privacy#send-message"
            className="underline"
          >
            {" "}
            privacy support
          </Link>
          . We will not disclose another customer's data without proper
          authorization.
        </p>
      </LegalSection>
      <LegalSection title="11. Return, deletion and retention">
        <p>
          Customers may retrieve available event history through supported APIs
          during the applicable retention period. Standard event history windows are 7 days on Free, 30 days on Flex and 90 days on Team. Custom allows configurable retention of 7–90 days with extensions through 360 days under its order. Shorter agreed retention and existing purchase terms continue to apply. Eligible terminal records are removed by scheduled pruning; these windows are not exact physical deletion deadlines.
          Associated incoming payload cleanup
          follows eligible delivery cleanup. Minimal payload-free replay
          receipts may remain for a longer default of 365 days. Pending events,
          invoices, audit records, backups or records preserved for a lawful
          reason follow separate schedules.
        </p>
        <p>
          Following closure or a valid deletion instruction, Hookstride will
          delete or de-identify customer payload data within applicable
          operational schedules, except where retention is necessary by law, for
          security or for an unresolved legal claim. Backups may age out under
          their separate lifecycle and remain restricted from ordinary access.
          Completed deletion requests must be respected when restoring backups
          before recovered data is made available for ordinary processing.
        </p>
      </LegalSection>
      <LegalSection title="12. Evidence and audits">
        <p>
          We will make available reasonable information necessary to demonstrate
          applicable processor obligations where legally required, subject to
          confidentiality, security, the rights of other customers, and
          technical feasibility. Any formal audit, penetration test, onsite
          inspection or third-party assurance engagement must be agreed in
          advance in writing and cannot compromise other tenants or production
          availability.
        </p>
      </LegalSection>
      <LegalSection title="13. Order of priority and liability">
        <p>
          When this DPA conflicts with the Terms over required processing of
          personal data, this DPA controls to that limited extent. An executed
          enterprise agreement or specific legally mandated processing clause
          takes priority according to its own provisions. Liability and remedies
          remain subject to the Terms, the relevant written agreement and rights
          that cannot lawfully be excluded.
        </p>
      </LegalSection>
      <LegalSection title="14. Changes and contact">
        <p>
          Changes to subprocessor usage, processing purposes or security
          practices that materially affect customer obligations will be
          reflected in the relevant public notice and communicated where
          applicable law or a written contract requires. Submit DPA, legal or
          privacy questions through
          <Link
            href="/support?topic=privacy#send-message"
            className="underline"
          >
            {" "}
            privacy support
          </Link>
          before processing sensitive or specially regulated information.
        </p>
      </LegalSection>
    </LegalShell>
  );
}
