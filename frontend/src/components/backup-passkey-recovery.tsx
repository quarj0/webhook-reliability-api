"use client";

import {useEffect,useRef,useState,type FormEvent} from "react";
import {useRouter} from "next/navigation";
import QRCode from "qrcode";
import {OneTimeSecretModal} from "@/components/one-time-secret-modal";
import {backupPasskeyApi,backupPasskeyRequest,backupPasskeySupported} from "@/lib/backup-passkey-browser";

const endpoint = "/api/auth/mfa/recovery";
type Replacement = {proof_id:string;secret:string;qr:string};
export function BackupPasskeyRecovery() {
  const router = useRouter();
  const [available,setAvailable] = useState(false);
  const [replacement,setReplacement] = useState<Replacement|null>(null);
  const [codes,setCodes] = useState<string[]>([]);
  const [code,setCode] = useState("");
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const flight = useRef(false);

  useEffect(()=>{
    if (!backupPasskeySupported()) return;
    const controller = new AbortController();
    backupPasskeyApi(endpoint,{action:"status"},controller.signal).then(data=>{
      if (!controller.signal.aborted) setAvailable(data.available===true);
    }).catch(()=>{});
    return ()=>controller.abort();
  },[]);

  async function start() {
    if (flight.current) return;
    flight.current=true;setBusy(true);setError("");
    try{
      const options=await backupPasskeyApi(endpoint,{action:"start"});
      const credential=await backupPasskeyRequest("get",options.publicKey as Record<string,unknown>);
      const proved=await backupPasskeyApi(endpoint,{action:"verify",proof_id:options.proof_id,credential});
      if(typeof proved.proof_id!=="string" || typeof proved.uri!=="string" || typeof proved.secret!=="string")
        throw new Error("Invalid recovery proof.");
      const qr=await QRCode.toDataURL(proved.uri,{margin:2,width:220});
      setReplacement({proof_id:proved.proof_id,secret:proved.secret,qr});
    }catch{setError("Backup passkey verification could not be completed. Nothing has been reset.");}
    finally{setBusy(false);flight.current=false;}
  }

  async function finish(event:FormEvent) {
    event.preventDefault();
    if (!replacement || flight.current) return;
    flight.current=true;setBusy(true);setError("");
    try{
      const data=await backupPasskeyApi(endpoint,{action:"reenroll",proof_id:replacement.proof_id,code:code.trim()});
      if(data.sign_in_again!==true || !Array.isArray(data.recovery_codes))throw new Error("Invalid recovery response.");
      setCodes(data.recovery_codes as string[]);setReplacement(null);setAvailable(false);
    }catch{setError("Could not verify the replacement authenticator. Your old authenticator remains active unless recovery already completed; sign in again if unsure.");}
    finally{setCode("");setBusy(false);flight.current=false;}
  }
  if(codes.length) return <OneTimeSecretModal secret={codes.join("\n")} copyLabel="Copy codes"
    title="Save your replacement recovery codes" description="Your previous authenticator, recovery codes and sessions have been revoked. Save these one-time codes, then sign in using your replacement authenticator."
    onDone={()=>{setCodes([]);router.replace("/login");router.refresh();}}/>;
  if (!available) return null;
  return <section className="mt-6 space-y-3 rounded-xl border border-zinc-800 bg-[#09090b] px-4 py-3">
    {!replacement ? <>
      <p className="text-xs leading-relaxed text-zinc-400">Lost your authenticator? A previously registered backup passkey can recover access after you verify a new authenticator.</p>
      <button className="inline-flex min-h-11 w-full items-center justify-center rounded-xl border border-orange-500/50 px-4 text-sm font-semibold text-orange-300 hover:bg-orange-500/10 disabled:opacity-50" type="button" disabled={busy} onClick={()=>void start()}>Use backup passkey to recover</button>
    </> : <form className="space-y-4" onSubmit={finish}>
      <h2 className="text-lg font-semibold">Verify a replacement authenticator</h2>
      <p className="text-xs leading-relaxed text-zinc-400">Your existing authenticator stays active until the new one is verified. Completing recovery signs out all old sessions and requires a new sign-in.</p>
      {/* QR generated locally; never persisted. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={replacement.qr} alt="Replacement authenticator QR code" width={220} height={220} className="rounded bg-white p-2"/>
      <code className="block break-all text-sm">{replacement.secret}</code>
      <label className="block">New authenticator code
        <input className="mt-2 h-12 w-full rounded-xl border border-zinc-800 bg-[#09090b] px-4 font-mono text-base text-zinc-100 focus:border-orange-500 focus:outline-none disabled:opacity-50" required pattern="[0-9]{6}" inputMode="numeric" autoComplete="one-time-code" maxLength={6}
          value={code} onChange={e=>setCode(e.target.value)} disabled={busy}/>
      </label>
      <button className="inline-flex min-h-11 w-full items-center justify-center rounded-xl border border-orange-500/50 px-4 text-sm font-semibold text-orange-300 hover:bg-orange-500/10 disabled:opacity-50" disabled={busy}>Verify replacement authenticator</button>
      <button className="text-xs text-zinc-400 underline underline-offset-4 hover:text-orange-300" type="button" disabled={busy} onClick={()=>{setReplacement(null);setCode("");setError("");}}>Cancel recovery</button>
    </form>}
    {error && <p role="alert" className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">{error}</p>}
  </section>;
}
