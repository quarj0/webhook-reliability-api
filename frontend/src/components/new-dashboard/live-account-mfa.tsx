"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import Link from "next/link";
import { AuthenticatorSettings } from "@/components/authenticator-settings";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";
import { accountSecurityRequest } from "./account-security-request";

type Status = {
  enabled: boolean;
  can_enable?: boolean;
  can_disable: boolean;
  can_rotate?: boolean;
};

const endpoint = "/api/account/authenticator";
const button =
  "rounded-lg border border-zinc-700 px-3 py-2 text-xs text-zinc-100 hover:bg-zinc-800 disabled:opacity-50 cursor-pointer";
const primaryButton =
  "rounded-lg bg-indigo-500 px-3.5 py-2 text-xs font-semibold text-zinc-950 hover:bg-indigo-400 disabled:opacity-50 cursor-pointer";

export function LiveAccountMfa({
  onSessionChanged,
}: { onSessionChanged?: () => void } = {}) {
  const label = useId();
  const flight = useRef(false);
  const [status, setStatus] = useState<Status | null>(null);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState("");
  const [rotating, setRotating] = useState(false);
  const [enrollModalOpen, setEnrollModalOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [factor, setFactor] = useState("");
  const [rotationError, setRotationError] = useState("");
  const [codes, setCodes] = useState<string[]>([]);
  const [notice, setNotice] = useState("");

  function refresh() {
    setStatus(null);
    setError("");
    setVersion((v) => v + 1);
  }

  useEffect(() => {
    const controller = new AbortController();
    accountSecurityRequest<Status>(endpoint, undefined, controller.signal)
      .then((value) => {
        if (typeof value.enabled !== "boolean") {
          throw new Error("Authenticator settings are unavailable.");
        }
        if (!controller.signal.aborted) setStatus(value);
      })
      .catch((err: Error) => {
        if (!controller.signal.aborted) {
          setError(err.message || "Authenticator settings are unavailable.");
        }
      });
    return () => controller.abort();
  }, [version]);

  async function rotate(event: FormEvent) {
    event.preventDefault();
    if (flight.current || status?.enabled !== true || status.can_rotate !== true) {
      return;
    }
    flight.current = true;
    setBusy(true);
    setRotationError("");
    try {
      const result = await accountSecurityRequest<{ recovery_codes?: string[] }>(
        endpoint + "/recovery-codes",
        { code: factor.trim() },
      );
      if (!Array.isArray(result.recovery_codes) || !result.recovery_codes.length) {
        throw new Error("No recovery codes were returned.");
      }
      setCodes(result.recovery_codes);
      setRotating(false);
    } catch (err) {
      setRotationError(
        err instanceof Error ? err.message : "Could not rotate recovery codes.",
      );
    } finally {
      setFactor("");
      flight.current = false;
      setBusy(false);
    }
  }

  if (!status) {
    return error ? (
      <p role="status" className="text-zinc-400">
        {error}{" "}
        <button className="underline cursor-pointer" onClick={refresh}>
          Retry
        </button>
      </p>
    ) : (
      <p role="status" className="text-zinc-400">
        Loading authenticator settings…
      </p>
    );
  }

  return (
    <div className="space-y-3">
      <p className="text-zinc-300">
        TOTP Authenticator App:{" "}
        <strong>{status.enabled ? "Enabled" : "Disabled"}</strong>
      </p>

      {!rotating &&
        (status.enabled
          ? status.can_disable === true
          : status.can_enable === true) && (
          <AuthenticatorSettings
            enabled={status.enabled}
            canDisable={status.can_disable === true}
            onUpdated={() => {
              setNotice(
                status.enabled
                  ? "Two-step verification is off."
                  : "Two-step verification is enabled.",
              );
              refresh();
              onSessionChanged?.();
            }}
          />
        )}

      {!status.enabled && status.can_enable !== true && (
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            className={primaryButton}
            onClick={() => setEnrollModalOpen(true)}
          >
            Set up authenticator
          </button>
          <Link
            href="/mfa?settings=1"
            className="text-xs text-indigo-400 underline underline-offset-4 hover:text-indigo-300"
          >
            Open MFA enrollment page →
          </Link>
        </div>
      )}

      {enrollModalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Enable two-step verification"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-xs"
        >
          <div className="w-full max-w-md rounded-2xl border border-zinc-800 bg-[#111114] p-6 text-zinc-100 shadow-2xl">
            <div className="font-mono text-[10px] uppercase tracking-wider text-indigo-400">
              Account security
            </div>
            <h3 className="mt-1 text-lg font-semibold text-zinc-50">
              Enable TOTP in MFA flow
            </h3>
            <p className="mt-2 text-xs leading-relaxed text-zinc-400">
              Authenticator enrollment uses your MFA verification flow so your
              session state and recovery codes stay in sync.
            </p>
            <div className="mt-5 flex flex-wrap justify-end gap-2">
              <button
                type="button"
                className={button}
                onClick={() => setEnrollModalOpen(false)}
              >
                Cancel
              </button>
              <Link href="/mfa?settings=1" className={primaryButton}>
                Continue to MFA setup →
              </Link>
            </div>
          </div>
        </div>
      )}

      {status.enabled && status.can_rotate === true && !rotating && (
        <button
          className={button}
          type="button"
          onClick={() => {
            setRotating(true);
            setNotice("");
          }}
        >
          Rotate recovery codes
        </button>
      )}

      {rotating && (
        <form onSubmit={rotate} className="space-y-2">
          <p className="text-zinc-400">
            This replaces all existing recovery codes. Confirm with a current
            authenticator or recovery code.
          </p>
          <label htmlFor={label} className="block text-zinc-300">
            Current authenticator or recovery code
          </label>
          <input
            id={label}
            type="password"
            value={factor}
            onChange={(event) => setFactor(event.target.value)}
            required
            minLength={6}
            maxLength={32}
            autoComplete="one-time-code"
            disabled={busy}
            className="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-zinc-100 focus:border-indigo-500 focus:outline-none"
          />
          <div className="flex flex-wrap gap-2">
            <button className={primaryButton} type="submit" disabled={busy}>
              Confirm rotation
            </button>
            <button
              className={button}
              type="button"
              disabled={busy}
              onClick={() => {
                setRotating(false);
                setFactor("");
                setRotationError("");
              }}
            >
              Cancel
            </button>
          </div>
          {rotationError && (
            <p role="alert" className="text-rose-300">
              {rotationError}
            </p>
          )}
        </form>
      )}

      {notice && (
        <p role="status" className="text-zinc-300">
          {notice}
        </p>
      )}

      {codes.length > 0 && (
        <OneTimeSecretModal
          secret={codes.join("\n")}
          title="Save your new recovery codes"
          description="These codes are shown once. Your previous recovery codes no longer work."
          copyLabel="Copy codes"
          onDone={() => {
            setCodes([]);
            setNotice("Recovery codes rotated.");
          }}
        />
      )}
    </div>
  );
}