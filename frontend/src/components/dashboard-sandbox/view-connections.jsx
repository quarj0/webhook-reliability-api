import { useState } from "react";

export function SandboxConnectionManager({ connections, sources, endpoints, addConnection, setConnectionEnabled, removeConnection, transformMode }) {
  const [sourceId, setSourceId] = useState("");
  const [destinationId, setDestinationId] = useState("");
  const [eventFilter, setEventFilter] = useState("");
  const source = sources.find(item => item.id === sourceId);
  const destination = endpoints.find(item => item.id === destinationId);
  return <section className="hs-reference-settings-card space-y-4">
    <div><h2>Connections</h2><p>Saved rules in this project are simulated and never forward a request.</p></div>
    <form className="grid gap-3 sm:grid-cols-2" onSubmit={event => {
      event.preventDefault();
      if (!source || !destination) return;
      addConnection({ id: crypto.randomUUID(), sourceId, destinationId, sourceName: source.name,
        destinationName: destination.name, eventFilter: eventFilter.trim() || "*", contractMode: transformMode,
        enabled: true, forwarded24h: 0 });
      setEventFilter("");
    }}>
      <label className="grid gap-1 text-xs">Source<select value={sourceId} onChange={event => setSourceId(event.target.value)}>
        <option value="">Choose source</option>{sources.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <label className="grid gap-1 text-xs">Destination<select value={destinationId} onChange={event => setDestinationId(event.target.value)}>
        <option value="">Choose destination</option>{endpoints.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <label className="grid gap-1 text-xs">Event filter<input maxLength={180} placeholder="e.g. invoice.*" value={eventFilter} onChange={event => setEventFilter(event.target.value)}/></label>
      <button type="submit" disabled={!source || !destination} className="self-end rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white disabled:opacity-50">Save Test Connection</button>
    </form>
    {connections.length === 0 ? <p>No connections yet.</p> : <ul className="space-y-2">
      {connections.map(connection => <li key={connection.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-800 p-2 text-xs">
        <div><strong>{connection.sourceName} → {connection.destinationName}</strong><p>{connection.eventFilter} · {connection.contractMode}</p></div>
        <div className="flex gap-3"><button type="button" onClick={() => setConnectionEnabled(connection.id, connection.enabled === false)}>{connection.enabled === false ? "Resume" : "Pause"} connection</button>
          <button type="button" onClick={() => removeConnection(connection.id)}>Delete connection</button></div>
      </li>)}
    </ul>}
  </section>;
}
