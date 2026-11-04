"use client";

import { FormEvent, useState } from "react";

type RotationResponse = { recovery_codes?: string[]; detail?: string };

export function RecoveryCodeRotation() {
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function rotate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      !confirm(
        "Replace all current recovery codes? Your saved old codes will stop working immediately.",
      )
    )
      return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch(
        "/api/control/security/authenticator/recovery-codes/rotate",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ code: code.trim() }),
          cache: "no-store",
        },
      );
      const body = (await response.json()) as RotationResponse;
      if (!response.ok || !body.recovery_codes?.length) {
        setError(body.detail || "Could not replace your recovery codes.");
        return;
      }
      setCodes(body.recovery_codes);
      setCode("");
      setNotice(
        "Previous recovery codes have been revoked. Save these new codes now.",
      );
    } catch {
      setError("Could not connect to the security service.");
    } finally {
      setBusy(false);
    }
  }

  function download() {
    const content =
      "Hookstride recovery codes — keep private\n\n" + codes.join("\n") + "\n";
    const url = URL.createObjectURL(
      new Blob([content], { type: "text/plain" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = "hookstride-recovery-codes.txt";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 500);
  }

  if (codes.length)
    return (
      <section className="workspace-card" aria-label="New recovery codes">
        <h2>Save your new recovery codes</h2>
        <p role="status" className="workspace-note">
          {notice}
        </p>
        <p>
          These single-use codes are shown only once. Store them somewhere safe
          before closing this page.
        </p>
        <ul
          aria-label="New recovery codes"
          className="mfa-recovery-codes grid grid-cols-1 gap-3 rounded-lg p-5 font-mono text-sm font-semibold leading-6 tracking-wide sm:grid-cols-2"
        >
          {codes.map((value) => (
            <li key={value} className="break-all select-all">
              {value}
            </li>
          ))}
        </ul>
        <div className="mt-5 flex flex-wrap gap-3">
          <button type="button" className="workspace-button" onClick={download}>
            Download new recovery codes
          </button>
          <button
            type="button"
            className="workspace-button workspace-button-alt"
            onClick={() => {
              setCodes([]);
              setNotice("");
            }}
          >
            I have saved these
          </button>
        </div>
      </section>
    );

  return (
    <section className="workspace-card">
      <h2>Replace recovery codes</h2>
      <p>
        If a code has been exposed, lost or copied, generate a fresh set.
        <strong>
          {" "}
          Every previous recovery code will be revoked immediately.
        </strong>
      </p>
      <form onSubmit={rotate} className="workspace-field mt-5">
        <label htmlFor="rotate-mfa-code">
          Current authenticator or unused recovery code
        </label>
        <input
          id="rotate-mfa-code"
          type="text"
          autoComplete="one-time-code"
          minLength={6}
          maxLength={32}
          required
          value={code}
          onChange={(event) => setCode(event.target.value)}
          placeholder="Enter a current MFA code"
        />
        <div className="mt-4">
          <button className="workspace-button" type="submit" disabled={busy}>
            {busy ? "Replacing codes…" : "Generate new recovery codes"}
          </button>
        </div>
      </form>
      {error && (
        <p className="inline-error mt-3" role="alert">
          {error}
        </p>
      )}
      <p className="workspace-muted mt-3">
        A fresh MFA code is required. Email verification alone cannot replace
        recovery codes.
      </p>
    </section>
  );
}
