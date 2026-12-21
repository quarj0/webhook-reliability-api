"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import QRCode from "qrcode";
import { CopyIconButton } from "@/components/copy-icon-button";
import { pastedVerification } from "@/lib/pasted-verification";
import { accountSecurityRequest } from "./account-security-request";

const primary = "rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-300 disabled:opacity-50";
const secondary = "rounded-lg border border-zinc-700 px-3 py-2 text-xs text-zinc-100 hover:bg-zinc-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-300 disabled:opacity-50";

type Setup = { secret: string; qr: string };

function enrollmentCredentials(data: { secret?: unknown; uri?: unknown }) {
  if (typeof data.secret !== "string" || !/^[A-Z2-7]{16,128}$/i.test(data.secret) ||
      typeof data.uri !== "string" || data.uri.length > 1500) throw new Error("Authenticator setup did not return valid credentials.");
  const uri = new URL(data.uri);
  if (uri.protocol !== "otpauth:" || uri.host !== "totp" ||
      uri.searchParams.getAll("secret").length !== 1 ||
      uri.searchParams.get("secret")?.toUpperCase() !== data.secret.toUpperCase())
    throw new Error("Authenticator setup did not return valid credentials.");
  return {secret: data.secret, uri: data.uri};
}

export function DashboardMfaEnrollment({onCancel,onCompleted}: {
  onCancel: () => void;
  onCompleted: (codes: string[]) => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const work = useRef<AbortController | null>(null);
  const heading = useId();
  const description = useId();
  const [setup,setSetup] = useState<Setup | null>(null);
  const [busy,setBusy] = useState(false);
  const [code,setCode] = useState("");
  const [error,setError] = useState("");

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const previous = document.activeElement;
    dialog.showModal();
    return () => {
      work.current?.abort();
      if (dialog.open) dialog.close();
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
    };
  }, []);

  async function start() {
    if (work.current) return;
    const controller = new AbortController();
    work.current = controller;
    setBusy(true);
    setError("");
    try {
      const started = await accountSecurityRequest<{success?: unknown}>(
        "/api/auth/mfa/settings", {action: "enable"}, controller.signal,
      );
      if (started.success !== true) throw new Error("Could not start authenticator setup.");
      const enrolled = await accountSecurityRequest<{secret?: unknown; uri?: unknown}>(
        "/api/auth/mfa/enroll", {}, controller.signal,
      );
      const credential = enrollmentCredentials(enrolled);
      const qr = await QRCode.toDataURL(credential.uri,{margin:2,width:208}).catch(()=>"");
      if (!controller.signal.aborted) setSetup({secret:credential.secret,qr});
    } catch (err) {
      if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Could not start authenticator setup.");
    } finally {
      if (!controller.signal.aborted) {
        work.current=null;
        setBusy(false);
      }
    }
  }

  async function verify(value: string) {
    if (!setup || work.current || !/^\d{6}$/.test(value)) return;
    const controller = new AbortController();
    work.current = controller;
    setBusy(true);
    setError("");
    try {
      const result = await accountSecurityRequest<{success?: unknown; recovery_codes?: unknown}>(
        "/api/auth/mfa/complete",{code:value},controller.signal,
      );
      if (result.success !== true) throw new Error("Could not verify this code.");
      const codes = Array.isArray(result.recovery_codes) &&
        result.recovery_codes.every(item=>typeof item==="string" && item.length>0)
        ? result.recovery_codes as string[] : [];
      if (!controller.signal.aborted) {
        setSetup(null);
        setCode("");
        onCompleted(codes);
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        setCode("");
        setError(err instanceof Error ? err.message : "Could not verify this code.");
      }
    } finally {
      if (!controller.signal.aborted) {
        work.current=null;
        setBusy(false);
      }
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void verify(code);
  }

  return <dialog ref={dialogRef} aria-labelledby={heading} aria-describedby={description}
    onCancel={e=>{e.preventDefault();if(!work.current)onCancel();}}
    className="fixed inset-0 m-auto max-h-[90dvh] w-[calc(100%-2rem)] max-w-md overflow-y-auto rounded-2xl border border-zinc-800 bg-[#111114] p-6 text-zinc-100 shadow-2xl backdrop:bg-black/75 backdrop:backdrop-blur-xs">
    <div className="font-mono text-[10px] uppercase tracking-wider text-indigo-400">Account security</div>
    <h3 id={heading} className="mt-1 text-lg font-semibold text-zinc-50">Enable two-step verification</h3>
    <p id={description} className="mt-2 text-xs leading-relaxed text-zinc-400">
      {setup ? "Scan the QR code or enter the setup key in your authenticator app, then verify the six-digit code."
        : "Add an authenticator app to protect your account. You’ll stay on this page while you set it up."}
    </p>
    {setup ? <form className="mt-4 space-y-3" onSubmit={submit}>
      {/* The QR image is generated in this tab. Do not send the setup URI to an image service. */}
      {/* eslint-disable-next-line @next/next/no-img-element -- Inline, locally generated credential image. */}
      {setup.qr && <img src={setup.qr} alt="Scan this QR code with your authenticator app" width={208} height={208}
        className="mx-auto h-auto max-w-full rounded-lg bg-white" />}
      <div className="rounded-lg border border-zinc-800 bg-[#09090b] p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs text-zinc-300">Manual setup key</span>
          <CopyIconButton value={setup.secret} label="Copy setup key" />
        </div>
        <code className="block break-all text-xs text-indigo-200">{setup.secret}</code>
      </div>
      <label className="block space-y-1 text-xs text-zinc-300">
        <span>Authenticator code</span>
        <input autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" required maxLength={6}
          className="block w-full rounded-lg border border-zinc-700 bg-[#09090b] px-3 py-2 font-mono text-zinc-100 focus-visible:outline-2 focus-visible:outline-indigo-400"
          value={code} disabled={busy} onChange={e=>setCode(e.target.value.replace(/\D/g,""))}
          onPaste={event=>pastedVerification(event,"totp",value=>{setCode(value);void verify(value);})} />
      </label>
      {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" className={secondary} disabled={busy} onClick={onCancel}>Cancel</button>
        <button type="submit" className={primary} disabled={busy || code.length!==6}>{busy?"Verifying…":"Verify and enable"}</button>
      </div>
    </form> : <>
      {error && <p role="alert" className="mt-3 text-xs text-rose-300">{error}</p>}
      <div className="mt-5 flex flex-wrap justify-end gap-2">
        <button type="button" className={secondary} disabled={busy} onClick={onCancel}>Cancel</button>
        <button type="button" className={primary} disabled={busy} onClick={()=>void start()}>
          {busy?"Starting setup…":"Continue to MFA setup"}
        </button>
      </div>
    </>}
  </dialog>;
}
