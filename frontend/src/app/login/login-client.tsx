"use client";

import toast from "react-hot-toast";

import { FormEvent, Suspense, useEffect, useRef, useState } from "react";
import { pastedVerification } from "@/lib/pasted-verification";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowRight } from "lucide-react";
import { ThemeToggle } from "@/components/theme-toggle";
import {
  signInDestination,
  supportTicketDestination,
} from "@/lib/support-ticket";

type StartResponse = { challenge?: string; detail?: string };
type VerifyResponse = {
  detail?: string;
  requires_legacy_mfa?: boolean;
  requires_mfa?: boolean;
  enrollment_required?: boolean;
};
const legacyUrl = process.env.NEXT_PUBLIC_LEGACY_DASHBOARD_URL || "/";
const googleLoginUrl = "/api/auth/google/start";

function LoginContent({ googleEnabled }: { googleEnabled: boolean }) {
  const router = useRouter();
  const params = useSearchParams();
  const signup = params.get("signup") === "1";
  const next = params.get("next");
  const ticketDestination = supportTicketDestination(next);
  const googleHref = signup
    ? googleLoginUrl + "?intent=signup"
    : ticketDestination
      ? googleLoginUrl + "?next=" + encodeURIComponent(ticketDestination)
      : googleLoginUrl;
  const googleError = params.get("google_error");
  const [step, setStep] = useState<"email" | "verify">("email");
  const [email, setEmail] = useState("");
  const [workspaceName, setWorkspaceName] = useState("");
  const [challenge, setChallenge] = useState("");
  const [code, setCode] = useState("");

  const [requiresMfa, setRequiresMfa] = useState(false);
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  useEffect(() => {
    if (googleError) toast.error(googleError, { id: "google-sign-in-error" });
  }, [googleError]);

  async function submit(
    event: FormEvent<HTMLFormElement> | null,
    pastedCode?: string,
  ) {
    event?.preventDefault();
    if (submitting.current) return;
    const requestedWorkspace = workspaceName.trim();
    if (step === "email" && signup && !requestedWorkspace) {
      toast.error("Enter a workspace name.");
      return;
    }
    submitting.current = true;
    setBusy(true);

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
                  ...(signup ? { workspace_name: requestedWorkspace } : {}),
                }
              : { challenge, code: pastedCode ?? code },
          ),
        },
      );
      const data = (await response.json()) as StartResponse & VerifyResponse;
      if (!response.ok) {
        setRequiresMfa(Boolean(data.requires_legacy_mfa));
        toast.error(data.detail || "Request failed.");
        return;
      }
      if (step === "email") {
        if (!data.challenge) {
          toast.error("The server did not create a verification challenge.");
          return;
        }
        setChallenge(data.challenge);
        setStep("verify");
      } else {
        const destination = signInDestination(next);
        router.replace(
          data.requires_mfa
            ? "/mfa?next=" + encodeURIComponent(destination)
            : destination,
        );
        router.refresh();
      }
    } catch {
      toast.error("Could not connect to the authentication service.");
    } finally {
      submitting.current = false;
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
            Reliable webhook infrastructure for event-driven applications.
            Sign in securely without a password.
          </p>
          <div className="auth-points">
            <span>✓ Verified sign-in</span>
            <span>✓ Role-based access</span>
            <span>✓ Managed event delivery</span>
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
          {step === "verify" && (
            <p className="subtext">
              {signup
                ? `Check ${email.trim()} for a verification code to continue creating your workspace.`
                : `If you have an account with Hookstride, you'll receive a verification email at ${email.trim()}.`}
            </p>
          )}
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
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  disabled={busy}
                  value={code}
                  onPaste={(event) =>
                    pastedVerification(event, "email", (value) => {
                      setCode(value);
                      void submit(null, value);
                    })
                  }
                  onChange={(event) =>
                    setCode(event.target.value.toUpperCase())
                  }
                  placeholder="00000000"
                />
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
          {step === "email" && googleEnabled && (
            <>
              <div className="auth-divider">or</div>
              <a className="oauth-button" href={googleHref}>
                {signup ? "Create account with Google" : "Continue with Google"}
              </a>
            </>
          )}
          {signup && step === "email" && (
            <p className="auth-switch">
              {googleEnabled
                ? "By creating a workspace or continuing with Google, you agree to "
                : "By creating a workspace, you agree to "}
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

export default function LoginClient({
  googleEnabled,
}: {
  googleEnabled: boolean;
}) {
  return (
    <Suspense fallback={<div className="auth-page" aria-busy="true" />}>
      <LoginContent googleEnabled={googleEnabled} />
    </Suspense>
  );
}
