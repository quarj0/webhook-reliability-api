import { useState } from "react";
import { RefreshCw, Eye, EyeOff, Plus, Play, Pause, Send } from "lucide-react";
import { StatusPill } from "./primitives";

export function SandboxDestinations({ endpoints, revealedSecrets, setRevealedSecrets, setShowAddDestModal, currentPlan, triggerToast, handleToggleEndpoint, handleRotateEndpointSecret, onTestDestination, events = [], onUpdateDestination, onDeleteDestination, onUpdateAutoReplay, canAutoReplay = false, onSimulateRecovery, onRunScheduledSweep }) {
  const [selectedId, setSelectedId] = useState(null);
  const destination = endpoints.find(endpoint => endpoint.id === selectedId);
  if (destination) return <SandboxDestinationDetail key={destination.id} destination={destination}
    events={events.filter(event => event.destinationId === destination.id)} paidFeatures={["team", "flex"].includes(currentPlan.id)} onBack={() => setSelectedId(null)}
    onUpdate={onUpdateDestination} onDelete={onDeleteDestination} notify={triggerToast}
    canAutoReplay={canAutoReplay} onUpdateAutoReplay={onUpdateAutoReplay}
    onSimulateRecovery={onSimulateRecovery} onRunScheduledSweep={onRunScheduledSweep} />;
  return (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="text-xs text-zinc-400">
                    Using <strong className="text-zinc-100 font-mono">{endpoints.length}</strong> of{' '}
                    <span className="font-mono">{currentPlan.destinationLimit}</span> destinations on{' '}
                    {currentPlan.name} plan
                  </p>
                </div>
                <button
                  onClick={() => setShowAddDestModal(true)}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Register Destination
                </button>
              </div>

              <div className="space-y-3">
                {endpoints.map((ep) => {
                  const isRevealed = !!revealedSecrets[ep.id];
                  const metrics = mockDestinationHealth(events.filter(event => event.destinationId === ep.id));
                  return (
                    <section
                      key={ep.id}
                      aria-label={ep.name + " destination"}
                      className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="min-w-0 max-w-full">
                          <div className="flex flex-wrap items-center gap-2.5">
                            <h3 className="text-sm font-semibold text-zinc-100">{ep.name}</h3>
                            <StatusPill status={ep.status} />
                            <StatusPill status={ep.circuitState} />
                            <AutoReplayBadge enabled={canAutoReplay && readSandboxAutoReplay(ep).enabled} paused={ep.status === "Paused"} />
                          </div>
                          <p className="font-mono text-xs text-zinc-400 mt-1 [overflow-wrap:anywhere]">{ep.url}</p>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          <button type="button" onClick={() => setSelectedId(ep.id)} className={secondaryButton}>
                            Manage destination <span className="sr-only">{ep.name}</span>
                          </button>
                          <button
                            onClick={() => onTestDestination(ep.id)}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs text-zinc-200 cursor-pointer"
                          >
                            <Send className="w-3 h-3 text-indigo-400" />
                            Open Test Studio
                          </button>
                          <button
                            onClick={() => handleToggleEndpoint(ep.id)}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs text-zinc-200 cursor-pointer"
                          >
                            {ep.status === 'Paused' ? (
                              <>
                                <Play className="w-3 h-3 text-emerald-400" />
                                Resume
                              </>
                            ) : (
                              <>
                                <Pause className="w-3 h-3 text-amber-400" />
                                Pause
                              </>
                            )}
                          </button>
                        </div>
                      </div>

                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 pt-1 text-xs">
                        <div className="min-w-0 p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Success / Latency
                          </span>
                          <span className="font-mono text-zinc-200 mt-0.5 block">
                            {metrics.successRate == null ? "No simulated deliveries" : `${metrics.successRate}% · ${metrics.meanDuration ?? "—"} ms`}
                          </span>
                        </div>
                        <div className="min-w-0 p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Rate & Concurrency
                          </span>
                          <span className="font-mono text-zinc-200 mt-0.5 block">
                            {ep.rateLimit} • {ep.concurrency}
                          </span>
                        </div>
                        <div className="min-w-0 p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Simulated Queue
                          </span>
                          <span className="font-mono text-zinc-200 mt-0.5 block">
                            {metrics.retrying} retrying
                          </span>
                        </div>
                        <div className="min-w-0 p-2.5 rounded-lg bg-[#09090b] border border-zinc-800 flex items-center justify-between gap-2">
                          <div className="min-w-0">
                            <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                              HMAC Signing Secret
                            </span>
                            <span className="font-mono text-[11px] text-zinc-300 truncate block mt-0.5">
                              {isRevealed ? ep.secret : 'demo_signing_••••••••••••••••••••'}
                            </span>
                          </div>
                          <div className="flex items-center gap-1 shrink-0">
                            <button
                              onClick={() =>
                                setRevealedSecrets((prev) => ({ ...prev, [ep.id]: !prev[ep.id] }))
                              }
                              className="p-1 text-zinc-400 hover:text-zinc-200 cursor-pointer"
                              title="Toggle Secret Visibility"
                            >
                              {isRevealed ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                            </button>
                            <button
                              onClick={() => handleRotateEndpointSecret(ep.id)}
                              className="p-1 text-zinc-400 hover:text-amber-300 cursor-pointer"
                              title="Rotate Signing Secret"
                            >
                              <RefreshCw className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                      </div>
                      <SandboxAutoReplayControls
                        policy={readSandboxAutoReplay(ep)} canAutoReplay={canAutoReplay} paused={ep.status === "Paused"}
                        labelSuffix={ep.name} onChange={patch => onUpdateAutoReplay?.(ep.id, patch)}
                        onSimulateRecovery={onSimulateRecovery ? () => onSimulateRecovery(ep.id) : undefined}
                        onRunScheduledSweep={onRunScheduledSweep ? () => onRunScheduledSweep(ep.id) : undefined}
                      />
                    </section>
                  );
                })}
              </div>
            </div>
          );
}

const secondaryButton = "inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs text-zinc-200 cursor-pointer disabled:opacity-50";
const field = "w-full rounded-lg bg-[#09090b] border border-zinc-800 px-3 py-2 text-xs text-zinc-100";
const card = "rounded-xl bg-[#111113] border border-zinc-800/90 p-4 space-y-3";
const tabs = ["General", "Delivery", "Health"];

function mockDestinationHealth(events) {
  const delivered = events.filter(event => event.status === "Delivered").length;
  const failed = events.filter(event => event.status === "Failed / DLQ").length;
  const retrying = events.filter(event => event.status === "Retrying").length;
  const attempts = events.flatMap(event => event.attempts ?? []);
  const durations = attempts.map(attempt => attempt.durationMs).filter(value => Number.isFinite(value) && value >= 0);
  return {
    delivered, failed, retrying, attempts: attempts.length,
    successRate: delivered + failed ? Math.round(delivered / (delivered + failed) * 100) : null,
    meanDuration: durations.length ? Math.round(durations.reduce((sum, duration) => sum + duration, 0) / durations.length) : null,
  };
}

function SandboxDestinationDetail({ destination, events, paidFeatures, onBack, onUpdate, onDelete, notify,
  canAutoReplay, onUpdateAutoReplay, onSimulateRecovery, onRunScheduledSweep }) {
  const [tab, setTab] = useState("General");
  const [name, setName] = useState(destination.name);
  const [url, setUrl] = useState(destination.url);
  const [format, setFormat] = useState(destination.deliveryPolicy?.format ?? "envelope");
  const [mapping, setMapping] = useState(JSON.stringify(destination.deliveryPolicy?.mapping ?? {}, null, 2));
  const [confirming, setConfirming] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState(false);
  const health = mockDestinationHealth(events);

  function status(text, failed = false) {
    setMessage(text);
    setError(failed);
  }

  function saveGeneral(event) {
    event.preventDefault();
    let target;
    try { target = new URL(url.trim()); } catch { /* report below */ }
    if (!name.trim() || !target || target.protocol !== "https:" || target.username || target.password) {
      status("Enter a name and an HTTPS URL without embedded credentials.", true);
      return;
    }
    const saved = onUpdate?.(destination.id, { name: name.trim(), url: target.href });
    if (!onUpdate || saved === false) {
      status("Destination could not be updated.", true);
      return;
    }
    status("Test destination updated. No request was sent.");
  }

  function savePolicy(event) {
    event.preventDefault();
    if (!paidFeatures && format !== "envelope") {
      status("Flex and Team include original and mapped JSON. Use the standard envelope to save on Free.", true);
      return;
    }
    let map = {};
    if (format === "mapped") {
      try {
        map = JSON.parse(mapping);
        if (!map || typeof map !== "object" || Array.isArray(map) ||
          Object.keys(map).length < 1 || Object.keys(map).length > 24) throw new Error();
      } catch {
        status("Enter a JSON mapping object with 1–24 fields.", true);
        return;
      }
    }
    const saved = onUpdate?.(destination.id, { deliveryPolicy: { ...destination.deliveryPolicy, format, mapping: map } });
    if (!onUpdate || saved === false) {
      status("Delivery settings could not be saved.", true);
      return;
    }
    status("Simulated delivery settings saved.");
  }

  function remove(event) {
    event.preventDefault();
    if (confirmation !== destination.name) return;
    const removed = onDelete?.(destination.id, confirmation);
    if (!onDelete || removed === false) {
      status("Destination could not be deleted.", true);
      return;
    }
    onBack();
    notify?.("Test destination deleted", "Mock destination removed. No live settings changed.");
  }

  return (
    <section className="space-y-4" aria-label="Test destination details">
      <button type="button" className={secondaryButton} onClick={onBack}>← Destinations</button>
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold text-zinc-100">{destination.name}</h2>
        <StatusPill status={destination.status} />
        <span className="text-xs text-amber-300">Test Mode</span>
      </div>
      <nav className="inspector-detail-tabs" aria-label="Destination sections">
        {tabs.map(item => <button key={item} type="button" aria-pressed={tab === item}
          onClick={() => { setTab(item); setMessage(""); }}>{item}</button>)}
      </nav>
      {message && <p className="text-xs text-zinc-300" role={error ? "alert" : "status"}>{message}</p>}
      <section className={card} aria-label={tab}>
        {tab === "General" && <>
          <h3 className="font-semibold text-sm">General settings</h3>
          <form className="grid gap-3 sm:grid-cols-2" onSubmit={saveGeneral}>
            <label className="space-y-1 text-xs text-zinc-300">Destination name
              <input className={field} value={name} maxLength={120} onChange={event => setName(event.target.value)} required />
            </label>
            <label className="space-y-1 text-xs text-zinc-300">Destination URL
              <input className={field} type="url" value={url} onChange={event => setUrl(event.target.value)} required />
            </label>
            <div><button type="submit" className={secondaryButton}>Save changes</button></div>
          </form>
          <div className="space-y-2 border-t border-zinc-800 pt-3">
            {confirming ? <form className="space-y-2" onSubmit={remove}>
              <p className="text-xs text-zinc-400">Only the test destination is deleted. Previous simulated deliveries remain in the Inspector.</p>
              <label className="block space-y-1 text-xs text-zinc-300">Type {destination.name} to confirm
                <input className={field} autoComplete="off" value={confirmation} onChange={event => setConfirmation(event.target.value)} />
              </label>
              <button type="submit" className={secondaryButton} disabled={confirmation !== destination.name}>Confirm delete test destination</button>
              {" "}
              <button type="button" className={secondaryButton} onClick={() => setConfirming(false)}>Cancel</button>
            </form> : <button type="button" className={secondaryButton} onClick={() => { setConfirmation(""); setConfirming(true); }}>
              Delete test destination
            </button>}
          </div>
        </>}
        {tab === "Delivery" && <>
          <h3 className="text-sm font-semibold">Delivery format &amp; authentication</h3>
          <p className="text-xs text-zinc-400">Saved as simulated configuration. Test Mode never contacts a receiver.</p>
          <form className="space-y-3" onSubmit={savePolicy}>
            <label className="block space-y-1 text-xs text-zinc-300">Payload format
              <select className={field} value={format} onChange={event => setFormat(event.target.value)}>
                <option value="envelope">Hookstride event envelope</option>
                <option value="raw" disabled={!paidFeatures}>Original JSON payload</option>
                <option value="mapped" disabled={!paidFeatures}>Mapped JSON payload</option>
              </select>
            </label>
            {format === "mapped" && <label className="block space-y-1 text-xs text-zinc-300">Field mapping (JSON)
              <textarea className={field} rows={6} value={mapping} onChange={event => setMapping(event.target.value)} />
            </label>}
            {!paidFeatures && <p className="text-xs text-zinc-400">Flex and Team include original and mapped JSON.</p>}
            <p className="text-xs text-zinc-400">Signing uses demo data. Real receiver credentials cannot be entered here.</p>
            <button type="submit" className={secondaryButton}>Save delivery settings</button>
          </form>
          <SandboxAutoReplayControls
            policy={readSandboxAutoReplay(destination)} canAutoReplay={canAutoReplay} paused={destination.status === "Paused"}
            labelSuffix={destination.name} onChange={patch => onUpdateAutoReplay?.(destination.id, patch)}
            onSimulateRecovery={onSimulateRecovery ? () => onSimulateRecovery(destination.id) : undefined}
            onRunScheduledSweep={onRunScheduledSweep ? () => onRunScheduledSweep(destination.id) : undefined}
          />
        </>}
        {tab === "Health" && <>
          <h3 className="text-sm font-semibold">Destination recovery</h3>
          <p className="text-xs text-zinc-400">Based only on recorded simulated deliveries. Receiver reachability is unavailable in Test Mode.</p>
          {events.length === 0 ? <p role="status" className="text-xs text-zinc-400">No simulated deliveries yet.</p> :
            <dl className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
              {Object.entries({ Delivered: health.delivered, Failed: health.failed, Retrying: health.retrying, Attempts: health.attempts }).map(([label, value]) =>
                <div key={label} className="rounded border border-zinc-800 bg-[#09090b] p-2">
                  <dt className="text-zinc-400">{label}</dt><dd className="font-mono">{value}</dd>
                </div>)}
            </dl>}
        </>}
      </section>
    </section>
  );
}

export function readSandboxAutoReplay(endpoint) {
  const policy = endpoint?.autoReplay;
  return {
    enabled: typeof policy?.enabled === "boolean" ? policy.enabled : endpoint?.deliveryPolicy?.autoReplay === true,
    mode: policy?.mode === "scheduled" ? "scheduled" : "on-recovery",
    maxAttempts: [3, 5, 10].includes(policy?.maxAttempts) ? policy.maxAttempts : 5,
    windowHours: 24,
  };
}

export function AutoReplayBadge({ enabled, paused = false }) {
  return <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${enabled
    ? "border-indigo-500/40 bg-indigo-500/15 text-indigo-200"
    : "border-zinc-700 bg-zinc-900 text-zinc-400"}`}>
    {enabled ? paused ? "Auto-Replay Paused" : "Auto-Replay ON" : "Manual Only"}
  </span>;
}

export function SandboxAutoReplayControls({ policy, canAutoReplay, labelSuffix, onChange,
  onSimulateRecovery, onRunScheduledSweep, registration = false, paused = false }) {
  const enabled = canAutoReplay && policy.enabled;
  const fieldLabel = labelSuffix ? " for " + labelSuffix : "";
  const toggleLabel = registration ? "Automatic Outage Replay (Optional)" : "Auto-Replay" + fieldLabel;
  const triggerClass = "rounded border border-zinc-800 bg-[#111113] px-2 py-1.5 text-zinc-200";
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-zinc-800 bg-[#09090b] p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        {registration && <span className="font-medium text-zinc-100">Automatic Outage Replay (Optional)</span>}
        <button type="button" role="switch" aria-label={toggleLabel} aria-checked={enabled} disabled={!canAutoReplay}
          onClick={() => onChange({ enabled: !policy.enabled })}
          className={`rounded border px-2.5 py-1 font-mono text-[11px] disabled:cursor-not-allowed disabled:opacity-60 ${enabled
            ? "border-indigo-500/40 bg-indigo-600/20 text-indigo-200"
            : "border-zinc-700 bg-zinc-900 text-zinc-400"}`}>
          {registration ? enabled ? "Enabled" : "Off" : enabled ? "Auto-Replay: Enabled" : "Auto-Replay: Off (Opt-in)"}
        </button>
        <span className="text-zinc-400">
          {!canAutoReplay ? "Automatic replay is available on Flex and Team."
            : enabled && paused ? "Auto-replay stays paused until the test destination resumes."
              : enabled ? "Simulates DLQ recovery without charging credits or sending webhooks."
              : "Failed test events wait for manual replay."}
        </span>
      </div>
      {enabled && <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
        <select aria-label={"Auto-Replay trigger" + fieldLabel} value={policy.mode}
          onChange={event => onChange({ mode: event.target.value })} className={triggerClass}>
          <option value="on-recovery">On Endpoint Recovery</option>
          <option value="scheduled">Scheduled Sweeps</option>
        </select>
        <select aria-label={"Auto-Replay cap" + fieldLabel} value={policy.maxAttempts}
          onChange={event => onChange({ maxAttempts: Number(event.target.value) })} className={triggerClass}>
          {[3, 5, 10].map(cap => <option key={cap} value={cap}>Max {cap} Replays</option>)}
        </select>
        {!registration && !paused && onSimulateRecovery &&
          <button type="button" className={secondaryButton} onClick={onSimulateRecovery}>Simulate recovery</button>}
        {!registration && !paused && policy.mode === "scheduled" && onRunScheduledSweep &&
          <button type="button" className={secondaryButton} onClick={onRunScheduledSweep}>Run scheduled sweep</button>}
      </div>}
    </div>
  );
}
