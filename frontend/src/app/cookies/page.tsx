import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";

import { LegalSection, LegalShell } from "@/components/legal-shell";

export const metadata: Metadata = publicMetadata(
  "Cookie and Storage Policy",
  "How Hookstride uses essential sign-in cookies and notice acknowledgement, and how you can control browser storage.",
  "/cookies",
);

export default function CookiesPage() {
  return (
    <LegalShell
      title="Cookie and Storage Policy"
      lastUpdated="25 December 2026"
      intro="Why we use browser storage, and the controls available to you."
    >
      <p>
        Hookstride uses essential cookies to sign users in and protect their
        accounts, and browser storage to remember acknowledgement of the cookie notice. A compact notice explains these uses on the public website;
        acknowledging it does not grant permission for advertising or tracking.
      </p>
      <LegalSection title="1. Sign-in and security">
        <p>
          Authentication cookies maintain your signed-in session. A temporary
          verification cookie may also be used during two-step authentication.
          These are necessary to use protected account features and are not
          advertising identifiers. The normal authenticated session lasts at
          most 12 hours, and a pending verification cookie lasts about 10
          minutes. Blocking these cookies can prevent sign-in.
        </p>
      </LegalSection>
      <LegalSection title="2. System appearance and notice acknowledgement">
        <p>
          The website follows your device's light or dark appearance setting.
          It does not save a separate theme preference. Browser local storage
          remembers whether you have acknowledged the cookie information notice
          until you clear site storage or use a private browsing session. This
          acknowledgement does not identify you for advertising purposes.
        </p>
      </LegalSection>
      <p>
        Temporary browser session storage may remember a checkout return so
        the billing interface can refresh verified payment information. It is
        not proof of payment and does not authorize a new charge.
      </p>
      <p>Support chat uses temporary session storage to resume the conversation in the current browser session and preserve safe retry information for a pending handoff. This storage is used for support operation, not advertising or payment authorization; clearing it may interrupt conversation continuity.</p>
      <LegalSection title="3. Third-party services">
        <p>
          If you choose a separate sign-in or checkout provider, that provider
          may use cookies on its own domain under its policies. Hookstride does
          not control those independent cookies.
        </p>
      </LegalSection>
      <LegalSection title="4. Optional analytics and advertising">
        <p>
          Hookstride does not intentionally set
          advertising or cross-site behavioral tracking cookies. If
          non-essential storage requiring consent is introduced, we will provide
          a genuine choice before setting it where required by law. The current
          information notice is not an opt-in to such storage.
        </p>
      </LegalSection>
      <LegalSection title="5. Your controls">
        <p>
          You can clear website data, block cookies or use private browsing
          through your browser settings. Blocking essential storage may affect
          sign-in; clearing site storage resets the notice acknowledgement. Read our{" "}
          <Link href="/privacy" className="underline">
            Privacy Policy
          </Link>{" "}
          for details about personal data. For a specific storage enquiry,{" "}
          <Link
            href="/support?topic=privacy#send-message"
            className="underline"
          >
            contact privacy support
          </Link>
          .
        </p>
      </LegalSection>
    </LegalShell>
  );
}
