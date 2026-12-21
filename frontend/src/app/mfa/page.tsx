"use client";

import toast from "react-hot-toast";

import { FormEvent, useEffect, useRef, useState } from "react";
import { pastedVerification } from "@/lib/pasted-verification";
import Link from "next/link";
import { useRouter } from "next/navigation";
import QRCode from "qrcode";
import { ThemeToggle } from "@/components/theme-toggle";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";
import { BackupPasskeyRecovery } from "@/components/backup-passkey-recovery";
import { signInDestination } from "@/lib/support-ticket";

type MFAStatus = {
  pending: boolean;
  enrollment_required?: boolean;
  can_skip?: boolean;
};
type Enrollment = { uri?: string; secret?: string; detail?: string };
type Complete = {
  success?: boolean;
  recovery_codes?: string[];
  detail?: string;
};

function redirectAfterMfa(): string {
  const search = new URLSearchParams(window.location.search);
  return search.get("settings") === "1"
    ? "/dashboard?section=account"
    : signInDestination(search.get("next"));
}

export default function MFAPage() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [enrolling, setEnrolling] = useState(false);
  const [canSkip, setCanSkip] = useState(false);
  const [uri, setUri] = useState("");
  const [manualKey, setManualKey] = useState("");
  const [qrImage, setQrImage] = useState("");
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState<string[]>([]);

  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);

  useEffect(() => {
    let cancelled = false;
    async function initialize() {
      try {
        const response = await fetch("/api/auth/mfa/status", {
          cache: "no-store",
        });
        const status = (await response.json()) as MFAStatus;
        if (!status.pending) {
          const destination = redirectAfterMfa();
          router.replace(
            destination === "/dashboard"
              ? "/login"
              : "/login?next=" + encodeURIComponent(destination),
          );
          return;
        }
        if (cancelled) return;
        setCanSkip(
          status.enrollment_required === true && status.can_skip === true,
        );
        if (status.enrollment_required) {
          setEnrolling(true);
          const setup = await fetch("/api/auth/mfa/enroll", { method: "POST" });
          const data = (await setup.json()) as Enrollment;
          if (!setup.ok || !data.uri || !data.secret) {
            if (!cancelled)
              toast.error(data.detail || "Could not start MFA enrollment.");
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
        if (!cancelled)
          toast.error("Could not connect to the security service.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void initialize();
    return () => {
      cancelled = true;
    };
  }, [router]);

  async function finish(
    event: FormEvent<HTMLFormElement> | null,
    pastedCode?: string,
    skip = false,
  ) {
    event?.preventDefault();
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);

    try {
      const response = await fetch("/api/auth/mfa/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          skip ? { skip: true } : { code: (pastedCode ?? code).trim() },
        ),
      });
      const result = (await response.json()) as Complete;
      if (!response.ok || !result.success) {
        toast.error(result.detail || "Invalid verification code.");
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
      toast.error("Security service unavailable.");
    } finally {
      submitting.current = false;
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
      {recovery.length > 0 && (
        <OneTimeSecretModal
          secret={recovery.join("\n")}
          title="Save your recovery codes"
          description="These single-use codes are shown only once. Save them before continuing."
          copyLabel="Copy codes"
          extraAction={{ label: "Download codes", onClick: download }}
          onDone={() => {
            setRecovery([]);
            router.replace(redirectAfterMfa());
            router.refresh();
          }}
        />
      )}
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
                disabled={busy}
                value={code}
                onPaste={(event) =>
                  pastedVerification(
                    event,
                    enrolling ? "totp" : "mfa",
                    (value) => {
                      setCode(value);
                      void finish(null, value);
                    },
                  )
                }
                onChange={(event) => setCode(event.target.value)}
                placeholder="000000"
              />
            </label>
            <button className="btn w-full" disabled={busy}>
              {busy ? "Verifying…" : "Verify and continue"}
            </button>
          </form>
        )}
        {!loading && canSkip && !recovery.length && (
          <div className="mt-5">
            <p className="muted mb-2 text-sm">
              We recommend an authenticator. You can add one later in Account
              settings.
            </p>
            <button
              type="button"
              className="muted underline"
              disabled={busy}
              onClick={() => void finish(null, undefined, true)}
            >
              Skip for now
            </button>
          </div>
        )}
        {!loading && !enrolling && !recovery.length && <BackupPasskeyRecovery />}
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
