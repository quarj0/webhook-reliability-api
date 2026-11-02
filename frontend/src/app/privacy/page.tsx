import type { Metadata } from "next";
import Link from "next/link";
import { LegalSection, LegalShell } from "@/components/legal-shell";

export const metadata: Metadata = { title: "Privacy Policy" };

export default function PrivacyPage() {
  return <LegalShell title="Privacy Policy">
    <p className="muted">This policy describes the information processed when you use Hookstride,
      its website, dashboard, and webhook delivery services.</p>
    <LegalSection title="Information we process">We process account email addresses, workspace
      details, authentication records, project configuration, submitted webhook content and
      metadata, delivery attempts, technical diagnostics, and IP addresses. If payments are
      enabled, a payment provider processes checkout information while Hookstride retains
      transaction references, plan information and payment status.</LegalSection>
    <LegalSection title="Why we process it">Information is used to authenticate accounts,
      deliver and retry events, maintain history, detect abuse, protect security, manage
      subscriptions and respond to support enquiries.</LegalSection>
    <LegalSection title="Webhook payload responsibility">Customers decide what data to send.
      Submit only information you are authorized to process and deliver to your configured
      receivers. Avoid sending passwords, credentials or unnecessary personal information.</LegalSection>
    <LegalSection title="Service providers and disclosures">Hosting, storage, databases, email,
      authentication and payment service providers may process information needed to operate
      Hookstride. Disclosure may also be necessary to comply with law or protect the service.</LegalSection>
    <LegalSection title="Security and retention">Hookstride uses access control, encrypted
      credentials and transport security. Event history and logs are retained according to
      configured service retention periods and operational obligations. No system guarantees
      absolute security.</LegalSection>
    <LegalSection title="Your rights">You may request access, correction or deletion of
      account information, subject to applicable law and security, billing or legal retention
      requirements. Workspace administrators can manage team access.</LegalSection>
    <LegalSection title="International processing and updates">Service providers may process
      information across countries. Material changes may be published here with an updated
      effective date.</LegalSection>
    <p className="muted">For privacy questions, please visit <Link href="/support" className="underline">Support</Link>.
      Before a commercial launch, the operating legal entity, verified privacy contact,
      provider list and retention schedule must be confirmed.</p>
  </LegalShell>;
}
