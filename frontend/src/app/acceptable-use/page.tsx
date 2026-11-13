import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";

import { LegalSection, LegalShell } from "@/components/legal-shell";

export const metadata: Metadata = publicMetadata(
  "Acceptable Use Policy",
  "Rules for authorized webhook delivery, public endpoints, fair use, security testing and safe integration practices at Hookstride.",
  "/acceptable-use",
);

export default function AcceptableUsePage() {
  return (
    <LegalShell
      title="Acceptable Use Policy"
      intro="Keep Hookstride reliable and safe for your projects and every other customer."
    >
      <p>
        This policy is part of the{" "}
        <Link href="/terms" className="underline">
          Terms of Service
        </Link>
        . It applies to use of the website, APIs, incoming webhook sources,
        destination URLs, credentials, and event traffic.
      </p>
      <LegalSection title="1. Authorized use only">
        <p>
          Use Hookstride only for systems, workspaces, destinations, devices and
          third-party services that you own, administer, or have explicit
          permission to integrate. Do not impersonate another user, bypass
          project controls, or submit webhooks to a destination without the
          receiving party's consent.
        </p>
      </LegalSection>
      <LegalSection title="2. Prohibited content and activities">
        <ul>
          <li>
            Malware, ransomware, credential theft, phishing, fraudulent
            transactions, deceptive messages or spam.
          </li>
          <li>
            Denial-of-service traffic, unauthorized stress testing, malicious
            scanning, automated exploitation or attempts to discover
            internal/private network services.
          </li>
          <li>
            Use of Hookstride as an unrestricted HTTP proxy, scraping service,
            botnet transport, spam relay, or means of evading network controls.
          </li>
          <li>
            Intentional quota circumvention, deceptive account creation,
            fraudulent payment activity, key sharing between unrelated users, or
            unauthorized resale.
          </li>
          <li>
            Interference with the availability, security, integrity or privacy
            of the Services or another tenant.
          </li>
          <li>
            Processing or distributing content that violates applicable law or
            third-party rights.
          </li>
        </ul>
      </LegalSection>
      <LegalSection title="3. Data minimization">
        <p>
          Send only data needed by your receivers. Do not embed API keys,
          passwords, recovery codes, card numbers, government identity scans,
          biometric templates, sensitive medical data, or other protected
          information in event payloads without a supported, lawful, separately
          agreed processing arrangement. Never use public test receivers with
          live personal data.
        </p>
      </LegalSection>
      <LegalSection title="4. Destination and provider responsibilities">
        <p>
          Configure publicly reachable, authorized HTTPS receiving endpoints.
          You must maintain signatures, TLS, idempotency controls, safe response
          behavior and sufficient capacity. You may not create routes to
          internal IP ranges, cloud metadata services, unauthorized third
          parties or endpoints designed to exploit redirects or DNS behavior.
        </p>
        <p>
          When connecting Paystack, Stripe, GitHub or a custom sender, you are
          responsible for the lawful use of its verification credentials. Some
          providers use high-trust full-access API keys to sign their webhooks;
          assess the risk before storing such credentials in any intermediary.
        </p>
      </LegalSection>
      <LegalSection title="5. High-risk and time-critical workflows">
        <p>
          Do not depend on asynchronous webhooks as the sole control path for
          emergency response, critical medical interventions, industrial safety
          shutoffs, physical access control, or other operations where a delayed
          or duplicated message could cause serious harm. Implement independent
          safeguards and fail-safe behavior for such systems.
        </p>
      </LegalSection>
      <LegalSection title="6. Resource limits and fair use">
        <p>
          Honor event quotas, payload limits, rate limits, fan-out limits and
          retry policies disclosed by the API or plan. Hookstride may throttle,
          queue, reject, or suspend traffic that creates an unreasonable risk to
          the service, other customers, receiving systems or upstream
          infrastructure. Contact support before planned high-volume testing.
        </p>
      </LegalSection>
      <LegalSection title="7. Security research">
        <p>
          You may report a suspected vulnerability in good faith through our
          <Link href="/security-policy" className="underline">
            {" "}
            Security Reporting Policy
          </Link>
          . Do not scan other users' data, test production denial-of-service
          conditions, exfiltrate secrets, or disclose a vulnerability publicly
          before we have had a reasonable opportunity to investigate. We do not
          operate a public bug-bounty reward program.
        </p>
      </LegalSection>
      <LegalSection title="8. Enforcement">
        <p>
          We may warn, rate-limit, block a destination, revoke credentials,
          suspend an account, or report unlawful activity as appropriate to the
          nature and seriousness of the concern. Where practical and safe, we
          will provide notice and an opportunity to remedy. You may appeal an
          enforcement decision through{" "}
          <Link
            href="/support?topic=security#send-message"
            className="underline"
          >
            support
          </Link>
          .
        </p>
      </LegalSection>
    </LegalShell>
  );
}
