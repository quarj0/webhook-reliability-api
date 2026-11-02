"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight } from "lucide-react";

type StartResponse = { challenge?: string; detail?: string };
type VerifyResponse = { detail?: string; requires_legacy_mfa?: boolean;
  requires_mfa?: boolean; enrollment_required?: boolean };
const legacyUrl = process.env.NEXT_PUBLIC_LEGACY_DASHBOARD_URL || "/";

function redirectAfterLogin(): string {
  const candidate = new URLSearchParams(window.location.search).get("next");
  return candidate && /^\/app\/invitations\/accept\/\?token=[A-Za-z0-9_-]{20,128}$/.test(candidate)
    ? candidate : "/dashboard";
}

export default function LoginPage() {
  const router = useRouter();
  const [step, setStep] = useState<"email" | "verify">("email");
  const [email, setEmail] = useState("");
  const [challenge, setChallenge] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [requiresMfa, setRequiresMfa] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      const response = await fetch(step === "email" ? "/api/auth/start" : "/api/auth/verify", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(step === "email" ? { email } : { challenge, code }),
      });
      const data = (await response.json()) as StartResponse & VerifyResponse;
      if (!response.ok) {
        setRequiresMfa(Boolean(data.requires_legacy_mfa));
        setError(data.detail || "Request failed.");
        return;
      }
      if (step === "email") {
        if (!data.challenge) { setError("The server did not create a verification challenge."); return; }
        setChallenge(data.challenge); setStep("verify");
      } else {
        const destination = redirectAfterLogin();
        router.replace(data.requires_mfa
          ? "/mfa?next=" + encodeURIComponent(destination) : destination);
        router.refresh();
      }
    } catch { setError("Could not connect to the authentication service."); }
    finally { setBusy(false); }
  }


  return <div className="auth-page">
    <Link href="/" className="auth-brand"><span className="auth-mark">W<span>.</span></span> HOOKSTRIDE</Link>
    <main className="auth-layout">
      <div className="auth-intro">
        <span className="eyebrow">RELIABLE EVENT INFRASTRUCTURE</span>
        <h1>Ship the event.<br/><em>We&apos;ll deliver it.</em></h1>
        <p>Signed webhooks, retries and delivery intelligence—without guesswork. Secure access to your workspace starts here.</p>
        <div className="auth-points"><span>✓ Verified sign-in</span><span>✓ One-time email codes</span><span>✓ Authenticator protection</span></div>
      </div>
      <section className="auth-card">
        <span className="eyebrow">ACCOUNT ACCESS</span>
        <h2>{step === "email" ? "Sign in to your workspace" : "Verify your email"}</h2>
        <p className="subtext">{step === "email" ? "We'll email a one-time sign-in code. No password required." : "Enter the eight-character code sent to " + email + "."}</p>
        <form onSubmit={submit}>
          {step === "email" ? <label className="auth-field"><span>Email address</span><input className="auth-input" required type="email" autoComplete="email" value={email} onChange={e=>setEmail(e.target.value)} placeholder="you@example.com"/></label>
            : <label className="auth-field"><span>Verification code</span><input className="auth-input" required minLength={8} maxLength={8} autoComplete="one-time-code" value={code} onChange={e=>setCode(e.target.value.toUpperCase())} placeholder="XXXXXXXX"/></label>}
          {error && <div role="alert" className="error mt-4">{error}</div>}
          {requiresMfa && <a className="btn secondary mt-4" href={legacyUrl}>Complete secure MFA <ArrowRight size={14}/></a>}
          <button className="primary-action auth-submit" disabled={busy} type="submit">{busy ? "Working..." : step === "email" ? "Send sign-in code" : "Verify and continue"}<span aria-hidden="true">→</span></button>
        </form>
        {step === "verify" && <button onClick={()=>{setStep("email");setError("");setRequiresMfa(false);}} className="auth-switch">Use a different email</button>}
        <Link href="/" className="back-link">← Back to Hookstride</Link>
      </section>
    </main>
  </div>;
}
