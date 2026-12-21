"use client";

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
    <div className="auth-page">
      <div className="auth-header">
        <Link href="/" className="auth-brand">Hookstride</Link>
        <ThemeToggle className="auth-theme-toggle" />
      </div>
      <main className="auth-layout">
        <section className="auth-intro">
          <div className="eyebrow">SECURE WORKSPACE ACCESS</div>
          <h1>Sign in with your <em>organization.</em></h1>
          <p>Use single sign-on for your enterprise workspace.</p>
        </section>
        <section className="auth-card">
          <h2>Enterprise SSO</h2>
          <p>Enter your work email. Only its company domain is sent to find your organization's identity provider.</p>
          {message && <p role="alert">{message}</p>}
          <form onSubmit={start} className="auth-form">
            <div className="field">
              <label htmlFor="company-email">Work email</label>
              <input id="company-email" type="email" required autoComplete="email" value={email}
                onChange={event => { setEmail(event.target.value); setError(""); }} maxLength={320} />
            </div>
            <button className="primary-action" type="submit">Continue with SSO <span>→</span></button>
          </form>
          <Link href="/login" className="auth-switch">Return to regular sign in</Link>
        </section>
      </main>
    </div>
  );
}
