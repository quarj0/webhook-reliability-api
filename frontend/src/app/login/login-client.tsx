"use client";

import "./hs-auth.css";
import toast from "react-hot-toast";

import { FormEvent, Suspense, useEffect, useRef, useState } from "react";
import { pastedVerification } from "@/lib/pasted-verification";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowRight, Shield } from "lucide-react";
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
// Replace with your actual SP-initiated SAML route if different.
const samlStartUrl = "/api/auth/saml/start";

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
  const [ssoOpen, setSsoOpen] = useState(false);
  const [ssoSlug, setSsoSlug] = useState("");
  const [challenge, setChallenge] = useState("");
  const [digits, setDigits] = useState(() => Array<string>(8).fill(""));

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

  function startSamlSso(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const slug = ssoSlug.trim().toLowerCase();
    if (!slug) {
      toast.error("Enter your organization or IdP connection slug.");
      return;
    }
    const query = new URLSearchParams({ org: slug });
    if (ticketDestination) query.set("next", ticketDestination);
    router.push(`${samlStartUrl}?${query.toString()}`);
  }

  function focusDigit(index: number) {
    const input = digitInputs.current[index];
    input?.focus();
    input?.select();
  }

  function updateDigits(nextDigits: string[], fromPaste = false) {
    if (submitting.current || verificationFinished.current) return;
    if (nextDigits.some((value, index) => value !== digitValues.current[index])) {
      digitValues.current = nextDigits;
      verificationValue.current = nextDigits.every(Boolean) ? nextDigits.join("") : "";
      lastVerificationAttempt.current = null;
      setDigits(nextDigits);
    }
    const current = verificationValue.current;
    if (fromPaste || /^[0-9]{8}$/.test(current)) void submit(null, current);
  }

  function editDigit(index: number, value: string) {
    const characters = value.toUpperCase().replace(/[^0-9A-Z]/g, "");
    const nextDigits = [...digitValues.current];
    if (characters.length === 8) {
      updateDigits(characters.split(""), true);
      return;
    }
    nextDigits[index] = characters.at(-1) ?? "";
    updateDigits(nextDigits);
    if (characters && index < 7) focusDigit(index + 1);
  }

  return (
    <div className="hs-auth-shell">
      <header className="hs-auth-topbar">
        <Link href="/" className="hs-auth-brand">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/mark.svg" alt="" width={30} height={30} className="h-[30px] w-[30px] rounded-lg" />
          <span>Hookstride<span className="text-[#ff8b65]">.</span></span>
        </Link>
      </header>

      <main className="hs-auth-grid">
        <section>
          <div className="hs-auth-kicker">Webhook Operations Gate</div>
          <h1 className="hs-auth-title">
            Route every event.
            <br />
            <em>Own every retry.</em>
          </h1>
          <p className="hs-auth-copy">
            Authenticate into your Hookstride console via one-time email code,
            SAML SSO, or Google—with separate control and project key boundaries.
          </p>
          <div className="hs-auth-pills">
            <span>✓ SAML SSO &amp; OTP</span>
            <span>✓ Scoped control access</span>
            <span>✓ Replay-ready audit trail</span>
          </div>
        </section>

        <section className="hs-auth-panel">
          <div className="hs-auth-label">
            {signup ? "PROVISION WORKSPACE" : "CONSOLE ACCESS"}
          </div>
          <h2>
            {step === "verify"
              ? "Confirm your 8-char code"
              : signup
                ? "Launch a Hookstride org"
                : "Enter your workspace"}
          </h2>
          {step === "verify" && (
            <p className="hs-auth-sub">
              {signup
                ? `Sent a one-time code to ${email.trim()} to initialize your workspace.`
                : `If ${email.trim()} is registered, a verification code is on its way.`}
            </p>
          )}

          <form onSubmit={submit} className="hs-auth-form">
            {step === "email" ? (
              <>
                <div>
                  <label htmlFor="auth-email" className="hs-auth-label">
                    Work email
                  </label>
                  <input
                    id="auth-email"
                    className="hs-auth-input"
                    aria-label="Email address"
                    required
                    type="email"
                    autoComplete="email"
                    placeholder="oncall@company.com"
                    value={email}
                    onChange={(event) => setEmail(event.target.value)}
                  />
                </div>
                {signup && (
                  <div>
                    <label htmlFor="auth-workspace" className="hs-auth-label">
                      Organization name
                    </label>
                    <input
                      id="auth-workspace"
                      className="hs-auth-input"
                      type="text"
                      required
                      maxLength={120}
                      autoComplete="organization"
                      placeholder="Acme Checkout"
                      value={workspaceName}
                      onChange={(event) => setWorkspaceName(event.target.value)}
                    />
                  </div>
                )}
              </>
            ) : (
              <fieldset style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
                <legend className="hs-auth-label">Verification code</legend>
                <div className="hs-auth-digits">
                  {digits.map((digit, index) => (
                    <input
                      key={index}
                      ref={(input) => {
                        digitInputs.current[index] = input;
                      }}
                      className="hs-auth-digit"
                      aria-label={`Digit ${index + 1} of 8`}
                      required
                      inputMode="numeric"
                      autoCapitalize="characters"
                      spellCheck={false}
                      autoComplete={index === 0 ? "one-time-code" : "off"}
                      disabled={busy}
                      value={digit}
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
                        } else if (
                          event.key === "Backspace" &&
                          !digitValues.current[index] &&
                          index > 0
                        ) {
                          event.preventDefault();
                          editDigit(index - 1, "");
                          focusDigit(index - 1);
                        }
                      }}
                    />
                  ))}
                </div>
              </fieldset>
            )}

            {requiresMfa && (
              <a className="hs-auth-oauth" href={legacyUrl}>
                Complete secure MFA <ArrowRight size={14} />
              </a>
            )}

            <button
              className="hs-auth-submit"
              disabled={busy}
              type="submit"
              aria-label={
                step === "email" ? "Send sign-in code" : "Verify and continue"
              }
            >
              {busy
                ? "Working..."
                : step === "email"
                  ? "Email me a code"
                  : "Verify and open console"}
              <span aria-hidden="true">→</span>
            </button>
          </form>

          {step === "email" && (
            <>
              <div className="hs-auth-divider">federated &amp; SSO</div>
              <div className="hs-auth-alt-stack">
                <button
                  type="button"
                  className="hs-auth-oauth"
                  aria-expanded={ssoOpen}
                  onClick={() => setSsoOpen((open) => !open)}
                >
                  <Shield size={14} aria-hidden="true" />
                  Continue with SAML SSO
                </button>
                {googleEnabled && (
                  <a className="hs-auth-oauth" href={googleHref}>
                    {signup ? "Provision with Google" : "Continue with Google"}
                  </a>
                )}
              </div>

              {ssoOpen && (
                <form onSubmit={startSamlSso} className="hs-auth-saml-box">
                  <label htmlFor="saml-org-slug" className="hs-auth-label">
                    SSO organization slug
                  </label>
                  <div className="hs-auth-saml-row">
                    <input
                      id="saml-org-slug"
                      className="hs-auth-input"
                      type="text"
                      placeholder="acme-okta"
                      value={ssoSlug}
                      onChange={(event) => setSsoSlug(event.target.value)}
                    />
                    <button type="submit" className="hs-auth-saml-btn">
                      Redirect to IdP
                    </button>
                  </div>
                </form>
              )}
            </>
          )}

          {signup && step === "email" && (
            <p className="hs-auth-legal">
              Provisioning binds your workspace to our{" "}
              <Link href="/terms">Terms</Link>,{" "}
              <Link href="/acceptable-use">Acceptable Use</Link>, and{" "}
              <Link href="/privacy">Privacy Policy</Link>.
            </p>
          )}

          <div className="hs-auth-meta">
            {step === "verify" ? (
              <button
                type="button"
                className="hs-auth-linkbtn"
                disabled={busy}
                onClick={() => {
                  verificationValue.current = "";
                  lastVerificationAttempt.current = null;
                  const emptyDigits = Array<string>(8).fill("");
                  digitValues.current = emptyDigits;
                  setDigits(emptyDigits);
                  setChallenge("");
                  setStep("email");
                  setRequiresMfa(false);
                }}
              >
                Change email address
              </button>
            ) : signup ? (
              <span>
                Already onboarded? <Link href="/login">Sign in</Link>
              </span>
            ) : (
              <span>
                Need a workspace?{" "}
                <Link href="/login?signup=1">Create one</Link>
              </span>
            )}
            <Link href="/docs">Docs →</Link>
          </div>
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
    <Suspense fallback={<div className="hs-auth-shell" aria-busy="true" />}>
      <LoginContent googleEnabled={googleEnabled} />
    </Suspense>
  );
}
