"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, ArrowRight, ShieldCheck } from "lucide-react";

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

  return <main className="hs-auth-page">
    <Link href="/" className="hs-auth-brand"><span className="hs-console-mark">W<span>.</span></span> Hookstride.</Link>
    <div className="hs-auth-layout">
      <section className="hs-auth-intro">
        <span className="hs-auth-eyebrow">SECURE WORKSPACE ACCESS</span>
        <h1>Secure your<br/><em>workspace.</em></h1>
        <p>Protect signing secrets, billing and membership with a second factor.</p>
        <div className="hs-auth-points"><span>✓ Passwordless sign-in</span><span>✓ Authenticator security</span><span>✓ Recovery codes</span></div>
      </section>
      <section className="hs-auth-card" aria-label="Sign in">
        <span className="hs-auth-eyebrow">ACCOUNT VERIFICATION</span>
        <h2>{step === "email" ? "Sign in to your workspace" : "Verify your email"}</h2>
        <p className="hs-auth-subtext">{step === "email" ? "Enter your email and we will send a one-time code." : "Enter the eight-character code sent to " + email + "."}</p>
        <form className="hs-auth-form" onSubmit={submit}>
          {step === "email" ? <label>Email address<input required type="email" autoComplete="email" value={email} onChange={e=>setEmail(e.target.value)} placeholder="you@example.com" /></label>
            : <label>Verification code<input required minLength={8} maxLength={8} autoComplete="one-time-code" value={code} onChange={e=>setCode(e.target.value.toUpperCase())} placeholder="XXXXXXXX" /></label>}
          {error && <div role="alert" className="hs-auth-error">{error}</div>}
          {requiresMfa && <a className="hs-auth-fallback" href={legacyUrl}>Complete secure MFA in Django dashboard <ArrowRight size={14}/></a>}
          <button className="hs-auth-submit" disabled={busy} type="submit">{busy ? "Working..." : step === "email" ? "Send verification code" : "Verify and continue"} <ArrowRight size={17}/></button>
        </form>
        {step === "verify" && <button onClick={()=>{setStep("email");setError("");setRequiresMfa(false);}} className="hs-auth-back">Use a different email</button>}
        <p className="hs-auth-note"><ShieldCheck size={15}/> Owners and admins must complete MFA before accessing the dashboard.</p>
        <Link href="/" className="hs-auth-return"><ArrowLeft size={14}/> Back to Hookstride</Link>
      </section>
    </div>
  </main>;
}
