"use client";
import { DashboardDate } from "./dashboard-date";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { backupPasskeyApi, backupPasskeyRequest, backupPasskeySupported } from "@/lib/backup-passkey-browser";

type Key = {id:string; created_at:string; last_used_at:string|null};
const endpoint = "/api/account/authenticator/backup-passkeys";
const button = "rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs font-medium text-zinc-100 hover:bg-zinc-800 disabled:opacity-50";

export function BackupPasskeySettings() {
  const [keys,setKeys] = useState<Key[]|null>(null);
  const [version,setVersion] = useState(0);
  const [action,setAction] = useState<{kind:"add"}|{kind:"revoke";id:string}|null>(null);
  const [code,setCode] = useState("");
  const [notice,setNotice] = useState("");
  const [busy,setBusy] = useState(false);
  const flight = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    backupPasskeyApi(endpoint,undefined,controller.signal).then(data => {
      if (!controller.signal.aborted && data.available === true && Array.isArray(data.passkeys))
        setKeys(data.passkeys as Key[]);
    }).catch(() => { if (!controller.signal.aborted) setKeys(null); });
    return () => controller.abort();
  },[version]);

  async function submit(event:FormEvent) {
    event.preventDefault();
    if (!action || flight.current) return;
    flight.current=true;setBusy(true);setNotice("");
    try {
      if (action.kind === "add") {
        const options = await backupPasskeyApi(endpoint,{action:"start",code:code.trim()});
        const credential = await backupPasskeyRequest("create",options.publicKey as Record<string,unknown>);
        await backupPasskeyApi(endpoint,{action:"complete",proof_id:options.proof_id,credential});
        setNotice("Backup passkey registered. Keep it independent from your authenticator.");
      } else {
        await backupPasskeyApi(endpoint,{action:"revoke",id:action.id,code:code.trim()});
        setNotice("Backup passkey revoked.");
      }
      setAction(null);setKeys(null);setVersion(v=>v+1);
    } catch {
      setNotice("Could not complete backup passkey operation. Verify a fresh authenticator code and try again.");
    } finally {setCode("");setBusy(false);flight.current=false;}
  }

  if (keys === null) return null;
  return <div className="space-y-3 border-t border-zinc-800/70 pt-4">
    <h3 className="text-sm font-semibold text-zinc-100">Backup recovery passkeys</h3>
    <p className="text-zinc-400">Use a backup passkey if you lose your authenticator and recovery codes. You will still have to sign in and verify a new authenticator. A backup passkey is not a normal sign-in method.</p>
    {keys.length === 0 && <p className="text-zinc-400">No backup passkeys registered.</p>}
    {keys.map(key=><div key={key.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-800 px-3 py-2">
      <span className="text-zinc-300">Backup passkey added <DashboardDate value={key.created_at.slice(0,10)}/></span>
      <button className={button} type="button" disabled={busy || !!action} onClick={()=>{setAction({kind:"revoke",id:key.id});setCode("");setNotice("");}}>Revoke</button>
    </div>)}
    {keys.length<5 && <button className={button} type="button" disabled={busy || !!action || !backupPasskeySupported()}
      onClick={()=>{setAction({kind:"add"});setCode("");setNotice("");}}>Add backup passkey</button>}
    {!backupPasskeySupported() && <p className="text-zinc-400">This browser does not support backup passkey enrollment.</p>}
    {action && <form className="space-y-2" onSubmit={submit}>
      <label className="block text-zinc-300">Current authenticator or recovery code
        <input className="mt-1 block w-full rounded-lg border border-zinc-700 bg-[#09090b] p-2 text-zinc-100" type="password"
          value={code} onChange={e=>setCode(e.target.value)} required minLength={6} maxLength={32}
          autoComplete="one-time-code" disabled={busy} />
      </label>
      <p className="text-zinc-400">{action.kind==="add"?"Verify a current factor before registering your passkey.":"Confirm removal of this backup credential."}</p>
      <div className="flex flex-wrap gap-2">
        <button className={button} disabled={busy} type="submit">{action.kind==="add"?"Register backup passkey":"Confirm revoke"}</button>
        <button className={button} disabled={busy} type="button" onClick={()=>{setAction(null);setCode("");}}>Cancel</button>
      </div>
    </form>}
    {notice && <p role="status" className="text-zinc-300">{notice}</p>}
  </div>;
}
