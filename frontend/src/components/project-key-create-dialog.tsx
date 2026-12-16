"use client";

import { useState, type FormEvent } from "react";
import { SettingsDialog } from "@/components/settings-dialog";
import styles from "./key-manager.module.css";

export const keyLifetimes = [
  ["7", "7 days"], ["30", "30 days"], ["90", "90 days (recommended)"],
  ["180", "180 days"], ["365", "1 year"], ["730", "2 years"],
  ["1095", "3 years"], ["3650", "Up to 10 years (higher risk)"],
];

const eventScopes = [
  { value: "events:write", label: "Send events" },
  { value: "events:read", label: "Read events" },
  { value: "events:replay", label: "Replay events" },
];

type KeyRequest = { name: string; expiresDays: number; scopes: string[] };

export function ProjectKeyCreateDialog({
  sandbox = false,
  busy = false,
  disabled = false,
  onClose,
  onCreate,
}: {
  sandbox?: boolean;
  busy?: boolean;
  disabled?: boolean;
  onClose: () => void;
  onCreate: (key: KeyRequest) => void | Promise<void>;
}) {
  const [name, setName] = useState("");
  const [days, setDays] = useState("90");
  const [scopes, setScopes] = useState<string[]>([]);
  const blocked = busy || disabled || !name.trim() || (sandbox && scopes.length === 0);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!blocked) void onCreate({ name: name.trim(), expiresDays: Number(days), scopes });
  }

  return (
    <SettingsDialog title="Generate API key" busy={busy} onClose={onClose}>
      <form className={styles.form} onSubmit={submit}>
        <label className="workspace-field">
          Key name
          <input required autoFocus maxLength={120} autoComplete="off" placeholder="Production API key"
            value={name} onChange={event => setName(event.target.value)} disabled={busy} />
        </label>
        <fieldset disabled={!sandbox || busy}>
          <legend>Event scopes</legend>
          {eventScopes.map(({ value, label }) => (
            <div key={value}>
              <label>
                <input type="checkbox" checked={scopes.includes(value)}
                  onChange={event => {
                    const checked = event.target.checked;
                    setScopes(current => checked ? [...current, value] : current.filter(scope => scope !== value));
                  }} />{" "}
                {label} <code>{value}</code>
              </label>
            </div>
          ))}
        </fieldset>
        {!sandbox && <p className="workspace-muted">Custom event scopes are unavailable in Live. The key uses the standard project permissions.</p>}
        <label className="workspace-field">
          Expires after
          <select aria-label="Key lifetime" value={days} onChange={event => setDays(event.target.value)} disabled={busy}>
            {keyLifetimes.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <div className="workspace-actions">
          <button className="workspace-button" disabled={blocked}>{busy ? "Generating…" : "Generate API key"}</button>
          <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={onClose}>Cancel</button>
        </div>
      </form>
    </SettingsDialog>
  );
}
