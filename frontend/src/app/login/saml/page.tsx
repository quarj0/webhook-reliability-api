"use client";

import "../hs-auth.css";

import { FormEvent, Suspense, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { emailCompanyDomain } from "@/lib/saml-domain";
import { ThemeToggle } from "@/components/theme-toggle";

export default function SAMLLoginPage() {
  return <Suspense fallback={null}><SAMLLoginForm /></Suspense>;
}

function SAMLLoginForm() {
  const [email, setEmail] = useState("");
  const [error, setError] = useState("");
  const unavailable = useSearchParams().get("unavailable") === "1";
  const message = error || (unavailable ? "Enterprise SSO is unavailable for this domain. Contact your administrator or use regular sign in." : "");
  function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const domain = emailCompanyDomain(email);
    if (!domain) { setError("Enter your company email address."); return; }
    // Top-level navigation allows the server's fixed cross-origin IdP redirect
    // without weakening the site's form-action CSP.
    window.location.assign(new URL("/api/auth/saml/start?domain=" + encodeURIComponent(domain), window.location.origin).href);
  }
  return (
    <div className="hs-auth-shell">
      <header className="hs-auth-topbar">
        <Link href="/" className="hs-auth-brand">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/mark.svg" alt="" width={30} height={30} className="h-[30px] w-[30px] rounded-lg" />
          <span>Hookstride<span className="text-[#ff8b65]">.</span></span>
        </Link>
        <ThemeToggle className="hs-auth-theme-toggle" />
      </header>
      <main className="hs-auth-grid">
        <section className="hs-auth-intro">
          <div className="hs-auth-kicker">SECURE WORKSPACE ACCESS</div>
          <h1 className="hs-auth-title">Sign in with your <em>organization.</em></h1>
          <p className="hs-auth-copy">Use single sign-on for your enterprise workspace.</p>
        </section>
        <section className="hs-auth-panel">
          <h2>Enterprise SSO</h2>
          <p className="hs-auth-sub">Enter your work email. Only its company domain is sent to find your organization's identity provider.</p>
          {message && <p role="alert" className="hs-auth-alert">{message}</p>}
          <form onSubmit={start} className="hs-auth-form">
            <div className="hs-auth-field">
              <label className="hs-auth-label" htmlFor="company-email">Work email</label>
              <input className="hs-auth-input" id="company-email" type="email" required autoComplete="email" value={email}
                onChange={event => { setEmail(event.target.value); setError(""); }} maxLength={320} />
            </div>
            <button className="hs-auth-submit" type="submit">Continue with SSO <span aria-hidden="true">→</span></button>
          </form>
          <div className="hs-auth-meta"><Link href="/login">Return to regular sign in</Link></div>
        </section>
      </main>
    </div>
  );
}
