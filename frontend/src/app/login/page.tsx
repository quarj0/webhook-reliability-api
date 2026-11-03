"use client";

import { FormEvent, Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowRight } from "lucide-react";
import { ThemeToggle } from "@/components/theme-toggle";

type StartResponse = { challenge?: string; detail?: string };
type VerifyResponse = {
  detail?: string;
  requires_legacy_mfa?: boolean;
  requires_mfa?: boolean;
  enrollment_required?: boolean;
};
const legacyUrl = process.env.NEXT_PUBLIC_LEGACY_DASHBOARD_URL || "/";
const googleLoginUrl = "/api/auth/google/start";

function redirectAfterLogin(): string {
  const candidate = new URLSearchParams(window.location.search).get("next");
  return candidate &&
    /^\/app\/invitations\/accept\/\?token=[A-Za-z0-9_-]{20,128}$/.test(
      candidate,
    )
    ? candidate
    : "/dashboard";
}

function LoginContent() {
  const router = useRouter();
  const params = useSearchParams();
  const signup = params.get("signup") === "1";
  const googleError = params.get("google_error");
  const [step, setStep] = useState<"email" | "verify">("email");
  const [email, setEmail] = useState("");
  const [workspaceName, setWorkspaceName] = useState("");
  const [challenge, setChallenge] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [requiresMfa, setRequiresMfa] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const response = await fetch(
        step === "email" ? "/api/auth/start" : "/api/auth/verify",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(
            step === "email"
              ? {
                  email,
                  ...(signup ? { workspace_name: workspaceName.trim() } : {}),
                }
              : { challenge, code },
          ),
        },
      );
      const data = (await response.json()) as StartResponse & VerifyResponse;
      if (!response.ok) {
        setRequiresMfa(Boolean(data.requires_legacy_mfa));
        setError(data.detail || "Request failed.");
        return;
      }
      if (step === "email") {
        if (!data.challenge) {
          setError("The server did not create a verification challenge.");
          return;
        }
        setChallenge(data.challenge);
        setStep("verify");
      } else {
        const destination = redirectAfterLogin();
        router.replace(
          data.requires_mfa
            ? "/mfa?next=" + encodeURIComponent(destination)
            : destination,
        );
        router.refresh();
      }
    } catch {
      setError("Could not connect to the authentication service.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-header">
        <Link href="/" className="auth-brand">
          <span className="auth-mark">
            W<span>.</span>
          </span>{" "}
          Hookstride
        </Link>
        <ThemeToggle className="auth-theme-toggle" />
      </div>
      <main className="auth-layout">
        <section className="auth-intro">
          <div className="eyebrow">RELIABLE EVENT INFRASTRUCTURE</div>
          <h1>
            Ship the event.
            <br />
            <em>We&apos;ll deliver it.</em>
          </h1>
          <p>
            Signed webhooks, retries and delivery intelligence — without
            passwords.
          </p>
          <div className="auth-points">
            <span>✓ Verified sign-in</span>
            <span>✓ Role-based access</span>
            <span>✓ Automatic retries</span>
          </div>
        </section>
        <section className="auth-card">
          <div className="small-kicker">
            {signup ? "CREATE YOUR WORKSPACE" : "WELCOME BACK"}
          </div>
          <h2>
            {step === "verify"
              ? "Verify your email"
              : signup
                ? "Start sending webhooks"
                : "Sign in to your workspace"}
          </h2>
          <p className="subtext">
            {step === "email"
              ? ""
              : signup
                ? "We sent a verification code to " + email + "."
                : "If an account exists for " + email +
                  ", a verification code will be sent."}
          </p>
          <form onSubmit={submit}>
            {step === "email" ? (
              <>
                <div className="field">
                  <label htmlFor="auth-email">Email</label>
                  <input
                    id="auth-email"
                    aria-label="Email address"
                    required
                    type="email"
                    autoComplete="email"
                    value={email}
                    onChange={(event) => setEmail(event.target.value)}
                  />
                </div>
                {signup && (
                  <div className="field">
                    <label htmlFor="auth-workspace">Workspace name</label>
                    <input
                      id="auth-workspace"
                      type="text"
                      required
                      maxLength={120}
                      autoComplete="organization"
                      value={workspaceName}
                      onChange={(event) => setWorkspaceName(event.target.value)}
                    />
                  </div>
                )}
              </>
            ) : (
              <div className="field">
                <label htmlFor="auth-code">Verification code</label>
                <input
                  id="auth-code"
                  aria-label="Verification code"
                  required
                  minLength={8}
                  maxLength={8}
                  autoComplete="one-time-code"
                  value={code}
                  onChange={(event) =>
                    setCode(event.target.value.toUpperCase())
                  }
                  placeholder="XXXXXXXX"
                />
              </div>
            )}
            {(error || googleError) && (
              <div role="alert" className="form-error">
                {error || googleError}
              </div>
            )}
            {requiresMfa && (
              <a className="button button-outline" href={legacyUrl}>
                Complete secure MFA <ArrowRight size={14} />
              </a>
            )}
            <button
              className="primary-action"
              disabled={busy}
              type="submit"
              aria-label={
                step === "email" ? "Send sign-in code" : "Verify and continue"
              }
            >
              {busy
                ? "Working..."
                : step === "email"
                  ? "Send verification code"
                  : "Verify and continue"}
              <span aria-hidden="true">→</span>
            </button>
          </form>
          {step === "email" && (
            <>
              <div className="auth-divider">or</div>
              <a
                className="oauth-button"
                href={signup ? googleLoginUrl + "?intent=signup" : googleLoginUrl}
              >
                {signup ? "Create account with Google" : "Continue with Google"}
              </a>
            </>
          )}
          {signup && step === "email" && (
            <p className="auth-switch">
              By creating a workspace or continuing with Google, you agree to
              the <Link href="/terms">Terms of Service</Link> and{" "}
              <Link href="/acceptable-use">Acceptable Use Policy</Link>. See our{" "}
              <Link href="/privacy">Privacy Policy</Link> for how account
              information is handled.
            </p>
          )}
          {step === "verify" ? (
            <button
              type="button"
              className="auth-switch auth-switch-button"
              onClick={() => {
                setStep("email");
                setError("");
                setRequiresMfa(false);
              }}
            >
              Use a different email
            </button>
          ) : (
            <p className="auth-switch">
              {signup ? (
                <>
                  Already have an account? <Link href="/login">Sign in</Link>
                </>
              ) : (
                <>
                  New here?{" "}
                  <Link href="/login?signup=1">Create a workspace</Link>
                </>
              )}
            </p>
          )}
          <Link href="/docs" className="back-link">
            ← Documentation
          </Link>
        </section>
      </main>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<div className="auth-page" aria-busy="true" />}>
      <LoginContent />
    </Suspense>
  );
}
