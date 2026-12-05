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
  const [digits, setDigits] = useState(() => Array<string>(8).fill(""));
  const [legacyEntry, setLegacyEntry] = useState(false);

  const [requiresMfa, setRequiresMfa] = useState(false);
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  const verificationFinished = useRef(false);
  const digitInputs = useRef<Array<HTMLInputElement | null>>([]);
  const digitValues = useRef(digits);
  const verificationValue = useRef("");
  const lastVerificationAttempt = useRef<string | null>(null);
  useEffect(() => {
    if (googleError) toast.error(googleError, { id: "google-sign-in-error" });
  }, [googleError]);

  async function submit(
    event: FormEvent<HTMLFormElement> | null,
    automaticCode?: string,
  ) {
    event?.preventDefault();
    if (submitting.current || verificationFinished.current) return;
    const verificationCode = automaticCode ?? verificationValue.current;
    if (step === "verify") {
      if (!/^(?:[0-9]{8}|[A-HJ-NP-Z2-9]{8})$/.test(verificationCode)) return;
      if (automaticCode !== undefined && lastVerificationAttempt.current === verificationCode) return;
      lastVerificationAttempt.current = verificationCode;
    }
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
              : { challenge, code: verificationCode },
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
        verificationFinished.current = true;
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
      if (!verificationFinished.current) {
        submitting.current = false;
        setBusy(false);
      }
    }
  }

  function focusDigit(index: number) {
    const input = digitInputs.current[index];
    input?.focus();
    input?.select();
  }

  function updateDigits(next: string[], fromPaste = false) {
    if (submitting.current || verificationFinished.current) return;
    if (next.some((value, index) => value !== digitValues.current[index])) {
      digitValues.current = next;
      verificationValue.current = next.every(Boolean) ? next.join("") : "";
      lastVerificationAttempt.current = null;
      setDigits(next);
    }
    const current = verificationValue.current;
    if (fromPaste || /^[0-9]{8}$/.test(current)) void submit(null, current);
  }

  function editDigit(index: number, value: string) {
    const characters = value.toUpperCase().replace(/[^0-9A-Z]/g, "");
    const next = [...digitValues.current];
    if (characters.length === 8) {
      // Some devices put a whole one-time code into the first input.
      updateDigits(characters.split(""), true);
      return;
    }
    next[index] = characters.at(-1) ?? "";
    updateDigits(next);
    if (characters && index < 7) focusDigit(index + 1);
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
              <fieldset className="field" style={{ border: 0, padding: 0, minWidth: 0 }}>
                <legend style={{ marginBottom: 8, padding: 0, fontWeight: 600 }}>Verification code</legend>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(8, minmax(0, 1fr))", gap: "clamp(3px, 1vw, 8px)" }}>
                  {digits.map((digit, index) => (
                    <input
                      key={index}
                      ref={(input) => { digitInputs.current[index] = input; }}
                      aria-label={`Digit ${index + 1} of 8`}
                      required
                      inputMode={legacyEntry ? "text" : "numeric"}
                      autoCapitalize="characters"
                      spellCheck={false}
                      autoComplete={index === 0 ? "one-time-code" : "off"}
                      disabled={busy}
                      value={digit}
                      style={{ width: "100%", minWidth: 0, textAlign: "center", paddingInline: 0 }}
                      onFocus={(event) => event.currentTarget.select()}
                      onPaste={(event) =>
                        pastedVerification(event, "email", (value) => {
                          updateDigits(value.split(""), true);
                          focusDigit(7);
                        })
                      }
                      onChange={(event) => editDigit(index, event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "ArrowLeft" && index > 0) {
                          event.preventDefault();
                          focusDigit(index - 1);
                        } else if (event.key === "ArrowRight" && index < 7) {
                          event.preventDefault();
                          focusDigit(index + 1);
                        } else if (event.key === "Backspace" && !digitValues.current[index] && index > 0) {
                          event.preventDefault();
                          editDigit(index - 1, "");
                          focusDigit(index - 1);
                        }
                      }}
                    />
                  ))}
                </div>
                <button type="button" className="auth-switch auth-switch-button" disabled={busy} aria-pressed={legacyEntry} onClick={() => setLegacyEntry(value => !value)}>
                  My code includes letters
                </button>
              </fieldset>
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
              disabled={busy}
              onClick={() => {
                verificationValue.current = "";
                lastVerificationAttempt.current = null;
                const emptyDigits = Array<string>(8).fill("");
                digitValues.current = emptyDigits;
                setDigits(emptyDigits);
                setLegacyEntry(false);
                setChallenge("");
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
