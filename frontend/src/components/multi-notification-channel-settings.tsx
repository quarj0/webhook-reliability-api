"use client";

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import toast from "react-hot-toast";
import { Hash, Mail, Webhook } from "lucide-react";

import { boundedBackendRead } from "@/lib/bounded-backend-read";
import {
  parseChannels, parseMultiChannelCredentials, type ChannelCredentials, type ChannelKind, type ChannelRow, type ChannelSnapshot,
} from "@/lib/notification-channels";

const labels: Record<ChannelKind, string> = {
  email: "Email", webhook: "Webhook", slack: "Slack", discord: "Discord", teams: "Microsoft Teams", pagerduty: "PagerDuty",
};
const badges = { email: <Mail size={17} />, webhook: <Webhook size={17} />, slack: <Hash size={17} />, discord: "D", teams: "T", pagerduty: "P" };
const instructions: Record<Exclude<ChannelKind, "email">, { label: string; help?: string }> = {
  webhook: { label: "HTTPS notification URL" },
  slack: { label: "Slack incoming webhook URL" },
  discord: { label: "Discord channel webhook URL" },
  teams: { label: "Teams Workflows URL", help: "Use the full URL from the Workflows app, including its query string." },
  pagerduty: { label: "PagerDuty Events API routing key", help: "Alerts trigger an incident. Recovery alerts do not automatically resolve it." },
};

type LoadState =
  | { kind: "loading" | "legacy" | "unavailable" }
  | { kind: "ready"; snapshot: ChannelSnapshot };

export function NotificationChannelLoader({ projectId, legacy }: { projectId: string; legacy: ReactNode }) {
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [retry, setRetry] = useState(0);
  const root = "/api/projects/" + projectId + "/alerts/channels";
  useEffect(() => {
    let current = true;
    void boundedBackendRead(
      signal => fetch(root, { signal, cache: "no-store" }), response => response.json(), 5000,
    ).then(result => {
      if (!current) return;
      const snapshot = parseChannels(result?.data);
      setState(result?.ok && snapshot ? { kind: "ready", snapshot } :
        { kind: result?.status === 404 ? "legacy" : "unavailable" });
    });
    return () => { current = false; };
  }, [root, retry]);
  if (state.kind === "legacy") return legacy;
  if (state.kind === "ready") return <ChannelSettings root={root} initial={state.snapshot} />;
  return (
    <section className="integration-card delivery-alerts-channels" aria-labelledby="channel-heading">
      <h2 id="channel-heading">Channels</h2>
      <p role="status">{state.kind === "loading" ? "Loading channels…" : "Could not load notification channels."}</p>
      {state.kind === "unavailable" && <button type="button" className="workspace-button workspace-button-alt" onClick={() => {
        setState({ kind: "loading" });
        setRetry(value => value + 1);
      }}>Try again</button>}
    </section>
  );
}

function ChannelSettings({ root, initial }: { root: string; initial: ChannelSnapshot }) {
  const [snapshot, setSnapshot] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [editing, setEditing] = useState<Exclude<ChannelKind, "email"> | null>(null);
  const [address, setAddress] = useState("");
  const [secret, setSecret] = useState("");
  const pending = useRef(false);
  const editor = useRef<HTMLFormElement>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    if (editing) editor.current?.querySelector<HTMLInputElement>("input")?.focus();
    else if (opener.current) {
      opener.current.focus();
      opener.current = null;
    }
  }, [editing]);
  const startEdit = (kind: Exclude<ChannelKind, "email"> | null) => {
    setEditing(kind);
    setAddress("");
    setSecret("");
  };

  async function request(
    method: "PATCH" | "PUT", kind: ChannelKind, input: ChannelCredentials | { enabled: boolean }, activate = false,
  ) {
    if (pending.current || uncertain) return;
    pending.current = true;
    setBusy(true);
    try {
      const result = await boundedBackendRead(
        signal => fetch(root + "/" + kind, {
          method, signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(input),
        }), response => response.json(), 8000,
      );
      const fresh = parseChannels(result?.data);
      const row = fresh?.channels.find(channel => channel.kind === kind);
      const confirmed = "enabled" in input ? row?.enabled === input.enabled : row?.configured;
      if (!result?.ok || !fresh || !confirmed) {
        if (result?.status === 400) {
          toast.error(method === "PUT" ? "Check the channel credentials and try again." : "This channel cannot be changed right now.");
        } else {
          setUncertain(true);
          startEdit(null);
          toast.error("Change not confirmed. Refresh before editing.");
        }
        return;
      }
      setSnapshot(fresh);
      if (activate) {
        const enabledResult = await boundedBackendRead(
          signal => fetch(root + "/" + kind, {
            method: "PATCH", signal, headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ enabled: true }),
          }), response => response.json(), 8000,
        );
        const enabledSnapshot = parseChannels(enabledResult?.data);
        if (!enabledResult?.ok || !enabledSnapshot ||
            enabledSnapshot.channels.find(channel => channel.kind === kind)?.enabled !== true) {
          setUncertain(true);
          startEdit(null);
          toast.error("Credentials saved. Refresh to confirm whether the channel turned on.");
          return;
        }
        setSnapshot(enabledSnapshot);
        startEdit(null);
        toast.success(labels[kind] + " alerts on.");
        return;
      }
      startEdit(null);
      toast.success("enabled" in input ? labels[kind] + (input.enabled ? " alerts on." : " alerts off.") :
        labels[kind] + " credentials saved.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function refresh() {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    try {
      const result = await boundedBackendRead(
        signal => fetch(root, { signal, cache: "no-store" }), response => response.json(), 5000,
      );
      const fresh = parseChannels(result?.data);
      if (!result?.ok || !fresh) {
        setUncertain(true);
        toast.error("Could not refresh channels.");
        return;
      }
      setSnapshot(fresh);
      setUncertain(false);
      startEdit(null);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editing) return;
    const input = parseMultiChannelCredentials(editing, editing === "pagerduty" ? { routing_key: address } :
      editing === "webhook" ? { url: address, secret } : { url: address });
    if (!input) {
      toast.error("Check the channel credentials and try again.");
      return;
    }
    void request("PUT", editing, input, !snapshot.channels.find(row => row.kind === editing)?.configured);
  }

  function toggle(row: ChannelRow, control: HTMLButtonElement) {
    if (!row.eligible && !row.enabled) return;
    if (!row.configured && row.kind !== "email") {
      opener.current = control;
      startEdit(editing === row.kind ? null : row.kind);
      return;
    }
    void request("PATCH", row.kind, { enabled: !row.enabled });
  }

  return (
    <section className="integration-card delivery-alerts-channels" aria-labelledby="channel-heading">
      <div className="delivery-alerts-summary-head"><div>
        <h2 id="channel-heading">Notification channels</h2>
        <p className="muted">Turn on any combination. Each alert counts once toward your allowance.</p>
      </div>
      {uncertain && <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={() => void refresh()}>Refresh channels</button>}
      </div>
      {uncertain && <p role="alert" className="muted">Channel settings are unconfirmed. Refresh before editing.</p>}
      <ul className="delivery-alerts-channel-list delivery-alerts-tile-grid">
        {snapshot.channels.map(row => {
          const { kind } = row;
          const label = labels[kind];
          const connection = !row.eligible ? "Unavailable for this project" :
            kind === "email" ? "Owner email" : row.configured ? "Connected" : kind === "webhook" ? "URL needed" : "Not connected";
          return <li key={kind} className="delivery-alerts-channel delivery-alerts-channel-tile" data-editing={editing === kind}>
            <div className="delivery-alerts-channel-head">
              <div className="delivery-alerts-channel-identity">
                <span aria-hidden="true" className="delivery-alerts-channel-icon" data-kind={kind}>{badges[kind]}</span>
                <div className="delivery-alerts-channel-label">
                  <h3>{label}</h3>
                  <p className="muted">{connection}{row.eligible && " · " + (row.enabled ? "On" : "Off")}</p>
                </div>
              </div>
              <div className="delivery-alerts-row-actions">
                {row.eligible && row.enabled && kind !== "email" &&
                  <button type="button" className="workspace-button workspace-button-alt" disabled={busy || uncertain}
                    aria-expanded={editing === kind} aria-controls={editing === kind ? "channel-credentials-" + kind : undefined}
                    onClick={event => {
                      opener.current = event.currentTarget;
                      startEdit(editing === kind ? null : kind);
                    }}>
                    {"Edit " + label}
                  </button>}
                {(row.eligible || row.enabled) &&
                  <button type="button" role="switch" aria-label={label + " notifications"} aria-checked={row.enabled}
                    disabled={busy || uncertain} onClick={event => toggle(row, event.currentTarget)}
                    aria-expanded={!row.configured ? editing === kind : undefined}
                    aria-controls={!row.configured && editing === kind ? "channel-credentials-" + kind : undefined}
                    className="delivery-alerts-switch">
                    <span className="delivery-alerts-switch-track" aria-hidden="true" />
                  </button>}
              </div>
            </div>
            {kind !== "email" && row.eligible && editing === kind && (
              <form id={"channel-credentials-" + kind} ref={editor} className="delivery-setup-widget delivery-alerts-config delivery-alerts-channel-form space-y-3" onSubmit={save}>
                <label className="workspace-field">
                  <span>{instructions[kind].label}</span>
                  <input type="password" autoComplete="off" value={address} maxLength={kind === "pagerduty" ? 32 : 2048}
                    required disabled={busy || uncertain} onChange={event => setAddress(event.target.value)} />
                </label>
                {instructions[kind].help && <p className="muted text-sm">{instructions[kind].help}</p>}
                {kind === "webhook" && <label className="workspace-field">
                  <span>Signing secret</span>
                  <input type="password" autoComplete="new-password" value={secret} minLength={32} maxLength={256}
                    required disabled={busy || uncertain} onChange={event => setSecret(event.target.value)} />
                  <span className="muted text-sm">32 to 256 characters, with no spaces.</span>
                </label>}
                <p className="muted text-sm">Credentials are stored securely and won’t be displayed again.</p>
                <div className="workspace-actions flex flex-wrap gap-2">
                  <button type="submit" className="workspace-button" disabled={busy || uncertain}>{busy ? "Saving…" : row.configured ? "Save changes" : "Save and turn on"}</button>
                  <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={() => startEdit(null)}>Cancel</button>
                </div>
              </form>
            )}
          </li>;
        })}
      </ul>
    </section>
  );
}
