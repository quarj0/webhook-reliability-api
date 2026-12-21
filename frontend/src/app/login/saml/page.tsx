"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";
import { ThemeToggle } from "@/components/theme-toggle";

export default function SAMLLoginPage() {
  const [workspace, setWorkspace] = useState("");
  function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(workspace)) return;
    // Top-level navigation allows the server's fixed cross-origin IdP redirect
    // without weakening the site's form-action CSP.
    window.location.assign(new URL("/api/auth/saml/start?workspace=" + encodeURIComponent(workspace), window.location.origin).href);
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
          <p>Enter the workspace ID from your organization's Hookstride administrator.</p>
          <form onSubmit={start} className="auth-form">
            <div className="field">
              <label htmlFor="workspace">Workspace ID</label>
            <input id="workspace" name="workspace" type="text" required autoComplete="off" value={workspace}
              onChange={event => setWorkspace(event.target.value)}
              pattern="[A-Fa-f0-9]{8}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{12}"
              maxLength={36} />
            </div>
            <button className="primary-action" type="submit">Continue with SSO <span>→</span></button>
          </form>
          <Link href="/login" className="auth-switch">Return to regular sign in</Link>
        </section>
      </main>
    </div>
  );
}
