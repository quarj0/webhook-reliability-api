"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";

export function AccountDeletion({ confirm = false }: { confirm?: boolean }) {
  const token = useRef("");
  const inFlight = useRef(false);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState("");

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
  }, [confirm]);

  async function submit() {
    if (inFlight.current) return;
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
        return;
      }
      token.current = "";
      setDone(true);
    } catch {
      setError("Could not connect to Hookstride. Try again.");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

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
      <button
        type="button"
        className="workspace-button workspace-button-danger"
        disabled={busy}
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
