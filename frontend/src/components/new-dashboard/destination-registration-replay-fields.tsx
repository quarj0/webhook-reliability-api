"use client";

import { ReplayTriggerHelp } from "./replay-trigger-help";
import { useState } from "react";
import type { DashboardRecoverySettings } from "@/lib/project-recovery";

const triggerLabels = {
  successful_delivery: "On Endpoint Recovery",
  scheduled_sweeps: "Scheduled Sweeps",
};

export function DestinationRegistrationReplayFields({ policy }: {
  policy: DashboardRecoverySettings | null | undefined;
}) {
  // Only a verified scoped policy supplies choices. The hidden form fields
  // appear after an explicit change; untouched forms inherit server handling.
  const [enabled, setEnabled] = useState(policy?.default_enabled === true);
  const [trigger, setTrigger] = useState<keyof typeof triggerLabels>(
    policy?.trigger ?? "successful_delivery",
  );
  const [cap, setCap] = useState(policy?.max_replays_per_event ?? 1);
  const [changed, setChanged] = useState(false);

  if (!policy?.available || !policy.configurable) return (
    <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 space-y-1">
      <p className="font-medium text-zinc-100">Automatic Outage Replay (Optional)</p>
      <p className="text-[11px] text-zinc-500">Automatic replay is currently unavailable for this project.</p>
    </div>
  );

  return (
    <fieldset className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 space-y-2.5">
      <legend className="sr-only">Automatic Outage Replay (Optional)</legend>
      <div className="flex items-center justify-between gap-2">
        <div>
          <p className="font-medium text-zinc-100">Automatic Outage Replay (Optional)</p>
          <p className="text-[11px] text-zinc-500">Choose how this destination recovers from outages.</p>
        </div>
        <button type="button" aria-label="Enable automatic outage replay" aria-pressed={enabled}
          onClick={() => { setEnabled(!enabled); setChanged(true); }}
          className={`px-2.5 py-1 rounded font-mono text-[11px] border cursor-pointer ${enabled
            ? "bg-indigo-600/20 text-indigo-200 border-indigo-500/40"
            : "bg-zinc-900 text-zinc-400 border-zinc-700"}`}>
          {enabled ? "Enabled" : "Off"}
        </button>
      </div>
      {changed && <input type="hidden" name="auto_replay_enabled" value={enabled ? "true" : "false"} />}
      {enabled && (
        <div className="grid grid-cols-2 gap-2 pt-1 font-mono text-[11px]">
          <label className="min-w-0 space-y-1 text-zinc-400">
            Recovery trigger
            <select aria-label="Recovery trigger" value={trigger} name={changed ? "auto_replay_trigger" : undefined}
              onChange={e => { setTrigger(e.target.value as keyof typeof triggerLabels); setChanged(true); }}
              className="w-full bg-[#111113] border border-zinc-800 rounded px-2 py-1.5 text-zinc-200">
              {policy.available_triggers.map(value => <option key={value} value={value}>{triggerLabels[value]}</option>)}
            </select>
          </label>
          <label className="min-w-0 space-y-1 text-zinc-400">
            Maximum replays per event
            <select aria-label="Maximum replays per event" value={cap} name={changed ? "auto_replay_max_replays" : undefined}
              onChange={e => { setCap(Number(e.target.value)); setChanged(true); }}
              className="w-full bg-[#111113] border border-zinc-800 rounded px-2 py-1.5 text-zinc-300">
              {Array.from({length:policy.plan_max_replays_per_event}, (_, i) => i+1).map(value =>
                <option key={value} value={value}>{value} {value === 1 ? "Replay" : "Replays"}</option>)}
            </select>
          </label>
          <div className="col-span-2">
            <ReplayTriggerHelp scheduled={trigger==="scheduled_sweeps"}/>
            <p className="font-sans text-xs text-zinc-400">Eligible HTTP 5xx failures · {policy.window_hours}h recovery window</p>
          </div>
        </div>
      )}
    </fieldset>
  );
}
