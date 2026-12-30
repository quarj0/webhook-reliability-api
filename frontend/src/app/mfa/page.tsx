"use client";

import toast from "react-hot-toast";

import { FormEvent, useEffect, useRef, useState } from "react";
import { pastedVerification } from "@/lib/pasted-verification";
import Link from "next/link";
import { useRouter } from "next/navigation";
import QRCode from "qrcode";
import { Check, Copy, KeyRound, ShieldCheck } from "lucide-react";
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
  const [copiedKey, setCopiedKey] = useState(false);

  useEffect(() => {
    if (!copiedKey) return;
    const timer = window.setTimeout(() => setCopiedKey(false), 1800);
    return () => window.clearTimeout(timer);
  }, [copiedKey]);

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

  async function copyManualKey() {
    if (!manualKey) return;
    try {
      await navigator.clipboard.writeText(manualKey);
      setCopiedKey(true);
    } catch {
      toast.error("Could not copy the setup key. Select it to copy manually.");
    }
  }

  const modeBadge = recovery.length
    ? "Recovery codes"
    : enrolling
      ? "TOTP enrollment"
      : "Step-up verification";

  return (
    <main className="mfa-page relative flex min-h-screen items-center justify-center bg-[#09090b] px-4 py-14 text-zinc-100">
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

      <div className="w-full max-w-lg rounded-2xl border border-zinc-800 bg-[#111114] p-7 shadow-2xl sm:p-9">
        <div className="flex items-center justify-between gap-3">
          <Link
            href="/"
            className="inline-flex items-center gap-2.5 text-sm font-semibold tracking-tight text-zinc-50"
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/mark.svg"
              alt=""
              width={28}
              height={28}
              className="h-7 w-7 rounded-lg"
            />
            <span>Hookstride<span className="text-[#ff8b65]">.</span></span>
          </Link>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-orange-500/30 bg-orange-500/10 px-2.5 py-1 font-mono text-[10px] uppercase tracking-wider text-orange-300">
            <ShieldCheck className="h-3 w-3" aria-hidden="true" />
            {modeBadge}
          </span>
        </div>

        <h1 className="mt-7 text-3xl font-bold tracking-tight text-zinc-50">
          {recovery.length
            ? "Save your recovery codes"
            : enrolling
              ? "Set up your authenticator"
              : "Two-step verification"}
        </h1>
        <p className="mt-3 text-sm leading-relaxed text-zinc-400">
          {recovery.length
            ? "These one-use recovery codes are shown once. Download and store them securely before continuing."
            : enrolling
              ? "Scan this QR code with an authenticator app, then enter its six-digit code."
              : "Enter a code from your authenticator app, or one of your saved recovery codes."}
        </p>

        {loading && (
          <div className="mt-6 flex items-center gap-2.5 rounded-xl border border-zinc-800 bg-[#09090b] px-4 py-3 font-mono text-xs text-zinc-400">
            <KeyRound className="h-4 w-4 text-orange-400" aria-hidden="true" />
            <span>Loading secure verification…</span>
          </div>
        )}

        {!loading && !recovery.length && enrolling && qrImage && (
          <div className="mt-6 space-y-4 rounded-xl border border-zinc-800 bg-[#09090b] p-5">
            <div className="flex flex-col items-start gap-4 sm:flex-row sm:items-center">
              {/* QR is generated locally in the user's browser from the temporary enrollment URI. */}
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                alt="Authenticator enrollment QR code"
                src={qrImage}
                width={176}
                height={176}
                className="shrink-0 rounded-xl border border-zinc-700 bg-white p-2"
              />
              <div className="min-w-0 flex-1 space-y-2">
                <div className="font-mono text-[10px] uppercase tracking-wider text-orange-400">
                  Manual setup key
                </div>
                <p className="text-xs leading-relaxed text-zinc-400">
                  Can&apos;t scan the code? Enter this Base32 key into 1Password,
                  Authy, or Google Authenticator.
                </p>
                <div className="flex items-start justify-between gap-2 rounded-lg border border-zinc-800 bg-[#111114] p-2.5">
                  <code className="break-all font-mono text-xs text-zinc-100">
                    {manualKey}
                  </code>
                  <button
                    type="button"
                    onClick={() => void copyManualKey()}
                    className="inline-flex shrink-0 items-center gap-1 rounded-md border border-zinc-700 bg-[#09090b] px-2 py-1 font-mono text-[10px] text-zinc-200 transition-colors hover:border-orange-500/60 cursor-pointer"
                  >
                    {copiedKey ? (
                      <>
                        <Check className="h-3 w-3 text-emerald-400" aria-hidden="true" />
                        Copied
                      </>
                    ) : (
                      <>
                        <Copy className="h-3 w-3" aria-hidden="true" />
                        Copy
                      </>
                    )}
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {!loading && !recovery.length && (!enrolling || Boolean(uri)) && (
          <form onSubmit={finish} className="mt-7 space-y-5">
            <label className="block">
              <span className="mb-2 block font-mono text-xs text-zinc-300">
                Verification or recovery code
              </span>
              <input
                className="h-12 w-full rounded-xl border border-zinc-800 bg-[#09090b] px-4 font-mono text-base tracking-[0.22em] text-zinc-100 placeholder:tracking-normal placeholder:text-zinc-500 transition-colors focus:border-orange-500 focus:outline-none disabled:opacity-50"
                required
                autoComplete="one-time-code"
                inputMode={enrolling ? "numeric" : "text"}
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

            <button
              type="submit"
              className="inline-flex h-11 w-full items-center justify-center rounded-xl bg-orange-500 px-5 text-sm font-semibold text-zinc-950 transition-colors hover:bg-orange-400 disabled:cursor-not-allowed disabled:bg-zinc-800 disabled:text-zinc-500 cursor-pointer"
              disabled={busy}
            >
              {busy ? "Verifying…" : "Verify and continue"}
            </button>
          </form>
        )}

        {!loading && canSkip && !recovery.length && (
          <div className="mt-5 rounded-xl border border-zinc-800/80 bg-[#09090b] px-4 py-3">
            <p className="text-xs leading-relaxed text-zinc-400">
              We recommend an authenticator. You can add one later in Account
              settings.
            </p>
            <button
              type="button"
              className="mt-2 font-mono text-xs text-orange-400 underline underline-offset-4 transition-colors hover:text-orange-300 disabled:opacity-50 cursor-pointer"
              disabled={busy}
              onClick={() => void finish(null, undefined, true)}
            >
              Skip for now
            </button>
          </div>
        )}

        {!loading && !enrolling && !recovery.length && <BackupPasskeyRecovery />}

        <div className="mt-7 flex flex-col gap-2.5 border-t border-zinc-800/80 pt-5 text-xs">
          <Link
            className="text-zinc-300 underline underline-offset-4 transition-colors hover:text-zinc-100"
            href="/login"
          >
            Return to sign in
          </Link>
          {!recovery.length && (
            <Link
              className="text-zinc-400 underline underline-offset-4 transition-colors hover:text-orange-300"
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
