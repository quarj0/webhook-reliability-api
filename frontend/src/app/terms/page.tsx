import type { Metadata } from "next";
import Link from "next/link";
import { LegalSection, LegalShell } from "@/components/legal-shell";

export const metadata: Metadata = { title: "Terms of Service" };

export default function TermsPage() {
  return <LegalShell title="Terms of Service">
    <p className="muted">These terms govern use of Hookstride's developer platform,
      workspace management and webhook delivery services.</p>
    <LegalSection title="Account responsibilities">Provide accurate registration details
      and protect credentials. Workspace owners are responsible for the actions of invited
      members and connected services.</LegalSection>
    <LegalSection title="Acceptable use">Use Hookstride lawfully. Do not send unauthorized
      personal information, malicious traffic, spam, harmful payloads or events to receiving
      endpoints without permission. Do not bypass quotas or attempt to access other tenants.</LegalSection>
    <LegalSection title="Customer content">You retain responsibility for submitted event
      content and confirm that you have the right to process and transmit it. You authorize
      Hookstride to store and deliver the payloads as needed for requested webhooks, retries
      and delivery diagnostics.</LegalSection>
    <LegalSection title="Delivery expectations">Hookstride provides asynchronous, at-least-once
      delivery rather than an exactly-once guarantee. Receivers must verify signatures, apply
      idempotency and handle retries, duplicates or out-of-order events. Availability can be
      affected by the receiver, networks, quotas and service interruptions.</LegalSection>
    <LegalSection title="Plans and payment">Applicable quotas, features and charges are shown
      before purchase. Checkout uses third-party payment services. Prepaid periods, credits
      and refunds are subject to the checkout conditions and applicable consumer law.
      A payment redirect alone does not activate a plan until its status is verified.</LegalSection>
    <LegalSection title="Security and service changes">Access may be limited to address misuse
      or security threats. The service may change, be interrupted or require maintenance.
      Customers may stop using it and request closure subject to lawful retention obligations.</LegalSection>
    <LegalSection title="Warranty and liability">Hookstride is not guaranteed to be uninterrupted
      or error-free. Rights and limitations under applicable law remain unaffected. Any
      negotiated service levels and commercial liability terms require an express agreement.</LegalSection>
    <p className="muted">For questions, visit <Link href="/support" className="underline">Support</Link>.
      The legal operator, jurisdiction, refund terms, liability provisions and dispute process
      must be reviewed and finalized before public commercial launch.</p>
  </LegalShell>;
}
