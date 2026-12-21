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
  return <section className="mt-6 space-y-3 border-t pt-4">
    {!replacement ? <>
      <p className="muted text-sm">Lost your authenticator? A previously registered backup passkey can recover access after you verify a new authenticator.</p>
      <button className="btn w-full" type="button" disabled={busy} onClick={()=>void start()}>Use backup passkey to recover</button>
    </> : <form className="space-y-4" onSubmit={finish}>
      <h2 className="text-lg font-semibold">Verify a replacement authenticator</h2>
      <p className="muted text-sm">Your existing authenticator stays active until the new one is verified. Completing recovery signs out all old sessions and requires a new sign-in.</p>
      {/* QR generated locally; never persisted. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={replacement.qr} alt="Replacement authenticator QR code" width={220} height={220} className="rounded bg-white p-2"/>
      <code className="block break-all text-sm">{replacement.secret}</code>
      <label className="block">New authenticator code
        <input className="field" required pattern="[0-9]{6}" inputMode="numeric" autoComplete="one-time-code" maxLength={6}
          value={code} onChange={e=>setCode(e.target.value)} disabled={busy}/>
      </label>
      <button className="btn w-full" disabled={busy}>Verify replacement authenticator</button>
      <button className="muted underline" type="button" disabled={busy} onClick={()=>{setReplacement(null);setCode("");setError("");}}>Cancel recovery</button>
    </form>}
    {error && <p role="alert" className="muted text-sm">{error}</p>}
  </section>;
}
