"use client";

import toast from "react-hot-toast";

import { FormEvent, useRef, useState } from "react";
import { pastedVerification } from "@/lib/pasted-verification";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";

type RotationResponse = { recovery_codes?: string[]; detail?: string };

export function RecoveryCodeRotation() {
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);

  async function rotate(
    event: FormEvent<HTMLFormElement> | null,
    pastedCode?: string,
  ) {
    event?.preventDefault();
    if (submitting.current) return;
    submitting.current = true;
    if (
      !confirm(
        "Replace all current recovery codes? Your saved old codes will stop working immediately.",
      )
    ) {
      submitting.current = false;
      return;
    }
    setBusy(true);

    try {
      const response = await fetch(
        "/api/control/security/authenticator/recovery-codes/rotate",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ code: (pastedCode ?? code).trim() }),
          cache: "no-store",
        },
      );
      const body = (await response.json()) as RotationResponse;
      if (!response.ok || !body.recovery_codes?.length) {
        toast.error(body.detail || "Could not replace your recovery codes.");
        return;
      }
      setCodes(body.recovery_codes);
      setCode("");
      toast.success(
        "Previous recovery codes have been revoked. Save these new codes now.",
      );
    } catch {
      toast.error("Could not connect to the security service.");
    } finally {
      submitting.current = false;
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

  return (
    <>
      {codes.length > 0 && (
        <OneTimeSecretModal
          secret={codes.join("\n")}
          title="Save your new recovery codes"
          description="Previous recovery codes have been revoked. These single-use codes are shown only once."
          copyLabel="Copy codes"
          extraAction={{ label: "Download codes", onClick: download }}
          onDone={() => setCodes([])}
        />
      )}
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
            disabled={busy}
            value={code}
            onPaste={(event) =>
              pastedVerification(event, "mfa", (value) => {
                setCode(value);
                void rotate(null, value);
              })
            }
            onChange={(event) => setCode(event.target.value)}
            placeholder="Enter a current MFA code"
          />
          <div className="mt-4">
            <button className="workspace-button" type="submit" disabled={busy}>
              {busy ? "Replacing codes…" : "Generate new recovery codes"}
            </button>
          </div>
        </form>

        <p className="workspace-muted mt-3">
          A fresh MFA code is required. Email verification alone cannot replace
          recovery codes.
        </p>
      </section>
    </>
  );
}
