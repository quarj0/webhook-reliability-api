"use client";

import { FormEvent, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import QRCode from "qrcode";
import { ThemeToggle } from "@/components/theme-toggle";

type MFAStatus = { pending: boolean; enrollment_required?: boolean };
type Enrollment = { uri?: string; secret?: string; detail?: string };
type Complete = {
  success?: boolean;
  recovery_codes?: string[];
  detail?: string;
};

function redirectAfterMfa(): string {
  const candidate = new URLSearchParams(window.location.search).get("next");
  return candidate &&
    /^\/app\/invitations\/accept\/\?token=[A-Za-z0-9_-]{20,128}$/.test(
      candidate,
    )
    ? candidate
    : "/dashboard";
}

export default function MFAPage() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [enrolling, setEnrolling] = useState(false);
  const [uri, setUri] = useState("");
  const [manualKey, setManualKey] = useState("");
  const [qrImage, setQrImage] = useState("");
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    async function initialize() {
      try {
        const response = await fetch("/api/auth/mfa/status", {
          cache: "no-store",
        });
        const status = (await response.json()) as MFAStatus;
        if (!status.pending) {
          router.replace("/login");
          return;
        }
        if (cancelled) return;
        if (status.enrollment_required) {
          setEnrolling(true);
          const setup = await fetch("/api/auth/mfa/enroll", { method: "POST" });
          const data = (await setup.json()) as Enrollment;
          if (!setup.ok || !data.uri || !data.secret) {
            if (!cancelled)
              setError(data.detail || "Could not start MFA enrollment.");
            return;
          }
          const image = await QRCode.toDataURL(data.uri, {
            margin: 2,
            width: 220,
          });
          if (!cancelled) {
            setUri(data.uri);
            setManualKey(data.secret);
            setQrImage(image);
          }
        }
      } catch {
        if (!cancelled) setError("Could not connect to the security service.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void initialize();
    return () => {
      cancelled = true;
    };
  }, [router]);

  async function finish(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/auth/mfa/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: code.trim() }),
      });
      const result = (await response.json()) as Complete;
      if (!response.ok || !result.success) {
        setError(result.detail || "Invalid verification code.");
        return;
      }
      if (result.recovery_codes?.length) {
        setRecovery(result.recovery_codes);
        setManualKey("");
        setUri("");
        setQrImage("");
        setCode("");
      } else {
        router.replace(redirectAfterMfa());
        router.refresh();
      }
    } catch {
      setError("Security service unavailable.");
    } finally {
      setBusy(false);
    }
  }

  function download() {
    const content =
      "Hookstride recovery codes — store privately\n\n" +
      recovery.join("\n") +
      "\n";
    const url = URL.createObjectURL(
      new Blob([content], { type: "text/plain" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = "hookstride-recovery-codes.txt";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 500);
  }

  return (
    <main className="wrap flex min-h-screen items-center justify-center py-14">
      <div className="mfa-theme-control">
        <ThemeToggle className="mfa-theme-toggle" />
      </div>
      <div className="panel w-full max-w-lg p-7 sm:p-9">
        <div className="brand">
          HOOKSTRIDE<span>.</span>
        </div>
        <h1 className="mt-7 text-3xl font-bold">
          {recovery.length
            ? "Save your recovery codes"
            : enrolling
              ? "Set up your authenticator"
              : "Two-step verification"}
        </h1>
        <p className="muted mt-3 leading-7">
          {recovery.length
            ? "These one-use recovery codes are shown once. Download and store them securely before continuing."
            : enrolling
              ? "Scan this QR code with an authenticator app, then enter its six-digit code."
              : "Enter a code from your authenticator app, or one of your saved recovery codes."}
        </p>
        {loading && <p className="muted mt-6">Loading secure verification…</p>}
        {!loading && !recovery.length && enrolling && qrImage && (
          <div className="mt-6">
            {/* QR is generated locally in the user's browser from the temporary enrollment URI. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              alt="Authenticator enrollment QR code"
              src={qrImage}
              width={220}
              height={220}
              className="rounded-lg bg-white p-2"
            />
            <p className="muted mt-4 text-sm">Manual setup key</p>
            <code className="mt-2 block break-all text-sm">{manualKey}</code>
          </div>
        )}
        {error && (
          <p className="error mt-5" role="alert">
            {error}
          </p>
        )}
        {!loading && !recovery.length && (!enrolling || Boolean(uri)) && (
          <form onSubmit={finish} className="mt-7 space-y-5">
            <label>
              <span className="mb-2 block text-sm">
                Verification or recovery code
              </span>
              <input
                className="field"
                required
                autoComplete="one-time-code"
                maxLength={32}
                value={code}
                onChange={(event) => setCode(event.target.value)}
                placeholder="000000"
              />
            </label>
            <button className="btn w-full" disabled={busy}>
              {busy ? "Verifying…" : "Verify and continue"}
            </button>
          </form>
        )}
        {recovery.length > 0 && (
          <div className="mt-7">
            <ul
              aria-label="Recovery codes"
              className="mfa-recovery-codes grid grid-cols-1 gap-3 rounded-lg p-5 font-mono text-sm font-semibold leading-6 tracking-wide sm:grid-cols-2"
            >
              {recovery.map((key) => (
                <li className="min-w-0 break-all select-all" key={key}>
                  {key}
                </li>
              ))}
            </ul>
            <div className="mt-6 flex flex-wrap gap-3">
              <button className="btn" onClick={download}>
                Download recovery codes
              </button>
              <button
                className="btn secondary"
                onClick={() => {
                  router.replace("/dashboard");
                  router.refresh();
                }}
              >
                I have saved these
              </button>
            </div>
          </div>
        )}
        <div className="mt-7 flex flex-wrap items-center gap-x-5 gap-y-3 text-sm">
          <Link className="muted underline" href="/login">
            Return to sign in
          </Link>
          {!recovery.length && (
            <Link
              className="muted underline"
              href="/support?topic=account#send-message"
            >
              Lost your authenticator and recovery codes? Get account recovery
              help
            </Link>
          )}
        </div>
      </div>
    </main>
  );
}
