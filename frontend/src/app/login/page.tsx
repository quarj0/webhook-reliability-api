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

  return <main className="wrap flex min-h-screen flex-col items-center justify-center py-16">
    <div className="w-full max-w-md">
      <Link href="/" className="mb-9 inline-flex items-center gap-2 text-sm muted"><ArrowLeft size={16}/> Back to Hookstride</Link>
      <div className="panel p-7 sm:p-9">
        <div className="brand mb-7">HOOKSTRIDE<span>.</span></div>
        <ShieldCheck size={27} className="text-emerald-300"/>
        <h1 className="mt-5 text-3xl font-bold tracking-tight">{step === "email" ? "Sign in securely" : "Verify your email"}</h1>
        <p className="muted mt-3 text-sm leading-6">{step === "email" ? "Enter your email and we'll send a one-time sign-in code." : "Enter the eight-character code sent to " + email + "."}</p>
        <form className="mt-8 grid gap-5" onSubmit={submit}>
          {step === "email" ? <label><span className="mb-2 block text-sm">Email address</span><input className="field" required type="email" autoComplete="email" value={email} onChange={e=>setEmail(e.target.value)} placeholder="you@example.com" /></label>
            : <label><span className="mb-2 block text-sm">Verification code</span><input className="field" required minLength={8} maxLength={8} autoComplete="one-time-code" value={code} onChange={e=>setCode(e.target.value.toUpperCase())} placeholder="XXXXXXXX" /></label>}
          {error && <div role="alert" className="error text-sm">{error}</div>}
          {requiresMfa && <a className="btn secondary" href={legacyUrl}>Complete secure MFA in Django dashboard <ArrowRight size={14}/></a>}
          <button className="btn" disabled={busy} type="submit">{busy ? "Working..." : step === "email" ? "Send sign-in code" : "Verify and continue"} <ArrowRight size={16}/></button>
        </form>
        {step === "verify" && <button onClick={()=>{setStep("email");setError("");setRequiresMfa(false);}} className="mt-5 text-sm muted hover:text-white">Use a different email</button>}
      </div>
      <p className="muted mt-6 text-center text-xs">Owners and admins must complete MFA before their dashboard session is issued.</p>
    </div>
  </main>;
}
