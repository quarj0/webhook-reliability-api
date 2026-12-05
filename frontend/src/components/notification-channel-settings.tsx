"use client";

import { NotificationChannelLoader } from "@/components/multi-notification-channel-settings";
import { useEffect, useRef, useState, type FormEvent } from "react";
import toast from "react-hot-toast";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parseChannelInput, parseChannelState, type ChannelKind, type ChannelState } from "@/lib/notification-channel";

const labels = { email: "Email", slack: "Slack", webhook: "Webhook" };
const order: ChannelKind[] = ["email", "webhook", "slack"];
export function NotificationChannelSettings({projectId, initial}: {projectId:string; initial:ChannelState|null}) {
  return <NotificationChannelLoader key={projectId} projectId={projectId}
    legacy={<LegacyNotificationChannelSettings projectId={projectId} initial={initial} />} />;
}

function LegacyNotificationChannelSettings({projectId, initial}: {projectId:string; initial:ChannelState|null}) {
  const [state,setState] = useState(initial);
  const [kind,setKind] = useState<ChannelKind | null>(null);
  const [url,setUrl] = useState("");
  const [secret,setSecret] = useState("");
  const [busy,setBusy] = useState(false);
  const [unknown,setUnknown] = useState(false);
  const pending = useRef(false);
  const editor = useRef<HTMLFormElement>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    if (kind) editor.current?.querySelector<HTMLElement>("input, button")?.focus();
    else if (opener.current) {
      if (opener.current.isConnected) opener.current.focus();
      else heading.current?.focus();
      opener.current = null;
    }
  }, [kind]);
  const root = "/api/projects/" + projectId + "/alerts/channel";
  async function refresh() {
    if (pending.current) return;
    pending.current=true; setBusy(true);
    try {
      const result=await boundedBackendRead(signal=>fetch(root,{signal,cache:"no-store"}),r=>r.json(),6000);
      const snapshot=parseChannelState(result?.data);
      if (!result?.ok || !snapshot) {setUnknown(true);return;}
      setState(snapshot);setKind(null);setUnknown(false);
    } finally {setUrl("");setSecret("");pending.current=false;setBusy(false);}
  }
  async function save(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || unknown || !kind || !state?.available.includes(kind)) return;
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
      setState(snapshot);setKind(null);toast.success("Notification channel saved.");
    } finally {setUrl("");setSecret("");pending.current=false;setBusy(false);}
  }
  return <section className="integration-card delivery-alerts-channels" aria-labelledby="channel-heading">
    <div className="delivery-alerts-summary-head">
      <div><h2 id="channel-heading" ref={heading} tabIndex={-1}>Notification channels</h2>
        <p className="muted">One channel receives failure and recovery alerts.</p>
      </div>
      {(!state || unknown) && <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={() => void refresh()}>Refresh</button>}
    </div>
    {!state ? <p role="status" className="muted">Could not load notification channels.</p> : <>
      <ul className="delivery-alerts-channel-list">
        {order.filter(item => state.available.includes(item) || state.selected === item).map(item => {
          const active = state.selected === item && state.active && !unknown;
          const available = state.available.includes(item);
          return <li key={item} className="delivery-alerts-channel">
            <div>
              <h3>{labels[item]}</h3>
              <p className="muted">{item === "email" ? "Verified workspace owner" :
                item === "webhook" ? "Your own signed alert endpoint" : "A Slack channel you connect"}</p>
            </div>
            <div className="delivery-alerts-row-actions">
              <span className="delivery-alerts-status" data-active={active}>
                {unknown ? "Unconfirmed" : active ? "Active" : available ? "Off" : "Unavailable"}
              </span>
              {available && !(item === "email" && active) && <button type="button" className="workspace-button workspace-button-alt"
                aria-expanded={kind === item} aria-controls={kind === item ? "notification-channel-configuration" : undefined}
                disabled={busy || unknown} onClick={event => {
                  opener.current = event.currentTarget;
                  setKind(kind === item ? null : item);setUrl("");setSecret("");
                }}>
                {active ? "Edit " + labels[item] : item === "email" ? "Use email" : "Connect " + labels[item]}
              </button>}
            </div>
          </li>;
        })}
      </ul>
      {kind && <form id="notification-channel-configuration" ref={editor} className="delivery-setup-widget delivery-alerts-config" onSubmit={save}>
        <fieldset disabled={busy || unknown}>
          <legend>{kind === "email" ? "Use email for new alerts" : "Set up " + labels[kind]}</legend>
          {kind !== "email" && <>
            <label className="workspace-field"><span>{kind === "slack" ? "Slack incoming webhook URL" : "HTTPS notification URL"}</span>
              <input type="password" autoComplete="off" value={url} onChange={e => setUrl(e.target.value)} required maxLength={2048} /></label>
            {kind === "webhook" && <label className="workspace-field"><span>Signing secret</span>
              <input type="password" autoComplete="new-password" value={secret} onChange={e => setSecret(e.target.value)} required minLength={32} maxLength={256} />
              <span className="muted text-sm">32 to 256 ASCII characters, no spaces.</span></label>}
          </>}
          <div className="delivery-alerts-row-actions">
            <button className="workspace-button" disabled={!state.available.includes(kind) || busy || unknown} type="submit">{busy ? "Saving…" : "Save channel"}</button>
            <button className="workspace-button workspace-button-alt" disabled={busy} type="button" onClick={() => {setKind(null);setUrl("");setSecret("");}}>Cancel</button>
          </div>
        </fieldset>
      </form>}
      {unknown && <p role="alert" className="muted">The current channel is unconfirmed. Refresh before editing.</p>}
    </>}
  </section>;
}
