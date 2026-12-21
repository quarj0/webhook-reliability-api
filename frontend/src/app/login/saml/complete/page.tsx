"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ThemeToggle } from "@/components/theme-toggle";

export default function SAMLCompletePage() {
  const router = useRouter();
  const proof = useRef("");
  const [ready, setReady] = useState(false);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    // The one-time proof is in a fragment, never sent as a URL/query or referrer.
    const candidate = new URLSearchParams(window.location.hash.slice(1)).get("challenge");
    if (candidate && /^[a-zA-Z0-9_-]{32,128}$/.test(candidate)) proof.current = candidate;
    window.history.replaceState(window.history.state, "", window.location.pathname);
    setReady(Boolean(proof.current));
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!proof.current || busy) return;
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/auth/saml/complete", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ challenge: proof.current, code }),
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || !data?.success) {
        setError(data?.detail ?? "Unable to complete SSO.");
        return;
      }
      proof.current = "";
      setCode("");
      router.replace("/dashboard");
      router.refresh();
    } catch {
      setError("Could not connect to the SSO service.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-header"><Link href="/" className="auth-brand">Hookstride</Link>
        <ThemeToggle className="auth-theme-toggle" /></div>
      <main className="auth-layout">
        <section className="auth-intro">
          <div className="eyebrow">SECURE WORKSPACE ACCESS</div>
          <h1>Verify your <em>sign-in.</em></h1>
          <p>Your organization has authenticated you. Hookstride also requires your existing authenticator.</p>
        </section>
        <section className="auth-card">
          <h2>Authenticator verification</h2>
          {ready ? (
            <form className="auth-form" onSubmit={submit}>
              <div className="field">
              <label htmlFor="mfa-code">Authenticator or recovery code</label>
              <input id="mfa-code" autoComplete="one-time-code" type="text" value={code}
                onChange={e => setCode(e.target.value)} required minLength={6} maxLength={32} />
              </div>
              {error && <p role="alert">{error}</p>}
              <button className="primary-action" type="submit" disabled={busy}>
                {busy ? "Verifying…" : "Verify and continue"} <span>→</span>
              </button>
            </form>
          ) : <p>SSO verification has expired. Please start again.</p>}
          <Link className="auth-switch" href="/login/saml">Restart SSO sign-in</Link>
          <p className="auth-switch">
            Lost your authenticator and recovery codes?{" "}
            <Link href="/support?topic=account#send-message">Get account recovery help</Link>.
            Support requires independent identity review. Email or SSO sign-in alone cannot reset MFA.
          </p>
        </section>
      </main>
    </div>
  );
}
