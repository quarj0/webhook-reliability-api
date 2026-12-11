"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";

export function AccountDeletion({ confirm = false, email }: { confirm?: boolean; email?: string }) {
  const token = useRef("");
  const inFlight = useRef(false);
  const [busy, setBusy] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState("");
  const [eligibility, setEligibility] = useState<"checking" | "ready" | "blocked">(
    confirm ? "checking" : "ready",
  );

  useEffect(() => {
    if (confirm && window.location.hash) {
      token.current =
        new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "";
      window.history.replaceState(
        window.history.state,
        "",
        window.location.pathname,
      );
    }
    if (!confirm) return;
    const controller = new AbortController();
    if (!/^[A-Za-z0-9_-]{43}$/.test(token.current)) {
      setError("Open a valid deletion link from your email.");
      setEligibility("blocked");
      return;
    }
    fetch("/api/account/deletion/confirm", {
      cache: "no-store",
      signal: controller.signal,
    }).then((response) => {
      if (controller.signal.aborted) return;
      if (response.ok) {
        setEligibility("ready");
      } else {
        setError(response.status === 403
          ? "Open the link in the original signed-in browser. This link cannot be used here."
          : "Could not verify this browser. Reopen the link from your email to retry.");
        setEligibility("blocked");
      }
    }).catch(() => {
      if (controller.signal.aborted) return;
      setError("Could not verify this browser. Reopen the link from your email to retry.");
      setEligibility("blocked");
    });
    return () => controller.abort();
  }, [confirm]);

  async function submit() {
    if (inFlight.current || eligibility !== "ready" || (!confirm && (!email || confirmation !== email))) return;
    if (confirm && !token.current) {
      setError("Open the deletion link from your email to continue.");
      return;
    }
    inFlight.current = true;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(
        "/api/account/deletion" + (confirm ? "/confirm" : ""),
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: confirm ? JSON.stringify({ token: token.current }) : "{}",
        },
      );
      const result = await response.json();
      if (response.status !== 202) {
        setError(result.detail || "Could not complete the request.");
        if (confirm && [400, 401, 403, 404].includes(response.status)) {
          setEligibility("blocked");
        }
        return;
      }
      token.current = "";
      if (confirm) {
        window.location.replace("/account/deletion/complete");
        return;
      }
      setDone(true);
    } catch {
      setError("Could not connect to Hookstride. Try again.");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  if (confirm && eligibility === "checking") return <p role="status">Verifying browser…</p>;
  if (confirm && eligibility === "blocked") return (
    <>
      <p className="error" role="alert">{error}</p>
      <Link href="/">Return to Hookstride</Link>
    </>
  );

  if (done) {
    return confirm ? (
      <p role="status">
        Account deletion is queued and access has been revoked.{" "}
        <Link href="/">Return to Hookstride</Link>
      </p>
    ) : (
      <p role="status">
        Check your email and open the link in this signed-in browser within 15
        minutes.
      </p>
    );
  }
  return (
    <>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!confirm && email && <>
        <label htmlFor="account-delete-confirmation">Type <strong>{email}</strong> to confirm account deletion.</label>
        <input id="account-delete-confirmation" value={confirmation} onChange={event => setConfirmation(event.target.value)} autoComplete="off" spellCheck={false} disabled={busy} />
      </>}
      <button
        type="button"
        className="workspace-button workspace-button-danger"
        disabled={busy || (!confirm && (!email || confirmation !== email))}
        onClick={() => void submit()}
      >
        {busy
          ? "Submitting…"
          : confirm
            ? "Permanently delete my account"
            : "Email a deletion link"}
      </button>
    </>
  );
}
