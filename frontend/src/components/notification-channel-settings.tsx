"use client";

import { NotificationChannelLoader } from "@/components/multi-notification-channel-settings";
import { useRef, useState, type FormEvent } from "react";
import toast from "react-hot-toast";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parseChannelInput, parseChannelState, type ChannelKind, type ChannelState } from "@/lib/notification-channel";

const labels = {email:"Email",slack:"Slack",webhook:"Custom signed webhook"};
export function NotificationChannelSettings({projectId, initial}: {projectId:string; initial:ChannelState|null}) {
  return <NotificationChannelLoader key={projectId} projectId={projectId}
    legacy={<LegacyNotificationChannelSettings projectId={projectId} initial={initial} />} />;
}

function LegacyNotificationChannelSettings({projectId, initial}: {projectId:string; initial:ChannelState|null}) {
  const [state,setState] = useState(initial);
  const [kind,setKind] = useState<ChannelKind>(initial?.selected ?? "email");
  const [url,setUrl] = useState("");
  const [secret,setSecret] = useState("");
  const [busy,setBusy] = useState(false);
  const [unknown,setUnknown] = useState(false);
  const pending = useRef(false);
  const root = "/api/projects/" + projectId + "/alerts/channel";
  async function refresh() {
    if (pending.current) return;
    pending.current=true; setBusy(true);
    try {
      const result=await boundedBackendRead(signal=>fetch(root,{signal,cache:"no-store"}),r=>r.json(),6000);
      const snapshot=parseChannelState(result?.data);
      if (!result?.ok || !snapshot) {setUnknown(true);return;}
      setState(snapshot);setKind(snapshot.selected);setUnknown(false);
    } finally {setUrl("");setSecret("");pending.current=false;setBusy(false);}
  }
  async function save(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || unknown || !state?.available.includes(kind)) return;
    const input=parseChannelInput(kind==="email"?{kind}:kind==="slack"?{kind,url}:{kind,url,secret});
    if (!input) {toast.error("Check the HTTPS URL and signing secret.");return;}
    if (!window.confirm("Use " + labels[kind] + " for new notifications? Pending external notifications for the previous configuration will be suppressed.")) return;
    pending.current=true;setBusy(true);
    try {
      const result=await boundedBackendRead(signal=>fetch(root,{
        method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(input),signal,
      }),r=>r.json(),12000);
      const snapshot=parseChannelState(result?.data);
      if (!result?.ok || !snapshot || snapshot.selected!==kind || !snapshot.active) {
        if (result?.status===400) {toast.error("Invalid or unavailable notification destination.");return;}
        setUnknown(true);toast.error("Save not confirmed. Refresh before making another change.");return;
      }
      setState(snapshot);setKind(snapshot.selected);toast.success("Notification channel saved.");
    } finally {setUrl("");setSecret("");pending.current=false;setBusy(false);}
  }
  return <section className="workspace-card" aria-labelledby="channel-heading">
    <div className="workspace-card-head"><div><h2 id="channel-heading">Notification channel</h2>
      <p>Choose one delivery channel for new terminal-failure and eligible recovery notifications. Each notification uses the same shared allowance; there is no automatic fan-out.</p></div>
      <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={()=>void refresh()}>Refresh</button></div>
    {!state ? <p role="status">Notification channels unavailable.</p> : <>
      <p role="status">Selected: <strong>{labels[state.selected]}</strong>{state.active ? "" : " · currently unavailable; new external notifications are suppressed."}</p>
      <form className="workspace-form-grid delivery-setup-widget" onSubmit={save}>
        <fieldset disabled={busy||unknown} className="workspace-full space-y-3">
          <label className="workspace-field"><span>Deliver through</span><select value={kind} onChange={e=>{setKind(e.target.value as ChannelKind);setUrl("");setSecret("");}}>
            {state.available.map(k=><option key={k} value={k}>{labels[k]}</option>)}
            {!state.available.includes(state.selected)&&<option value={state.selected} disabled>{labels[state.selected]} (unavailable)</option>}
          </select></label>
          {kind!=="email"&&<>
            <label className="workspace-field"><span>{kind==="slack"?"Slack incoming webhook URL":"HTTPS notification endpoint"}</span>
              <input type="password" autoComplete="off" value={url} onChange={e=>setUrl(e.target.value)} required maxLength={2048} placeholder={state.configured?"Enter a new URL to replace":"Paste URL"} /></label>
            {kind==="webhook"&&<label className="workspace-field"><span>Signing secret</span><input type="password" autoComplete="new-password" value={secret} onChange={e=>setSecret(e.target.value)} required minLength={32} maxLength={256} /><span className="workspace-muted text-sm">32–256 ASCII characters, no spaces. Your receiver verifies the timestamp and HMAC-SHA256 signature.</span></label>}
            <p className="workspace-muted text-sm">Credentials are encrypted and never displayed again. Only notification metadata is delivered, not original payloads, receiver responses or signing keys.</p>
          </>}
          <button className="workspace-button" disabled={!state.available.includes(kind)||busy||unknown} type="submit">{busy?"Saving…":"Save notification channel"}</button>
        </fieldset>
      </form>
      <p className="workspace-muted text-sm">The same verified owner who configures an external channel must enable the alert types below. The existing test email uses an included slot and tests email only. External delivery is retried with the same notification ID; your custom receiver should deduplicate it.</p>
      {unknown&&<p role="alert">Channel save or refresh is unconfirmed. Refresh before editing.</p>}
    </>}
  </section>;
}
