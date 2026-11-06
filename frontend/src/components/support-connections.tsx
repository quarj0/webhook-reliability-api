"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import toast from "react-hot-toast";
import { SupportCreateConnection } from "@/components/support-create-connection";

type Source = {
  id: string; name: string; provider: string; routing: string;
  reference_path: string; is_active: boolean;
};
type Update = { name: string; reference_path: string; is_active: boolean };
type Pending =
  | { type: "update"; id: string; data: Update }
  | { type: "delete"; id: string };

export function SupportConnections({
  projectId, onBack,
}: { projectId: string; onBack: () => void }) {
  const base = "/api/support/projects/" + projectId + "/connections";
  const [sources, setSources] = useState<Source[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editPath, setEditPath] = useState("");
  const [editActive, setEditActive] = useState(true);
  const [pending, setPending] = useState<Pending | null>(null);

  const reload = useCallback(async () => {
    const response = await fetch(base, { cache: "no-store" });
    const data = await response.json() as { sources?: Source[]; detail?: string };
    if (!response.ok) throw new Error(data.detail || "Connections unavailable.");
    setSources(Array.isArray(data.sources) ? data.sources : []);
  }, [base]);

  useEffect(() => {
    let live = true;
    fetch(base, { cache: "no-store" }).then(async (response) => {
      const data = await response.json() as { sources?: Source[]; detail?: string };
      if (!response.ok) throw new Error(data.detail || "Connections unavailable.");
      if (live) setSources(Array.isArray(data.sources) ? data.sources : []);
    }).catch((error) => {
      if (live) toast.error((error as Error).message);
    }).finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [base]);

  function beginEdit(source: Source) {
    setEditing(source.id);
    setEditName(source.name);
    setEditPath(source.reference_path);
    setEditActive(source.is_active);
    setPending(null);
  }

  function reviewUpdate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editing || !editName.trim()) return;
    setPending({
      type: "update", id: editing,
      data: { name: editName.trim(), reference_path: editPath.trim(), is_active: editActive },
    });
  }

  async function confirm() {
    if (!pending || busy) return;
    setBusy(true);
    try {
      const url = base + "/" + pending.id;
      const response = pending.type === "delete"
        ? await fetch(url, { method: "DELETE" })
        : await fetch(url, {
          method: "PATCH", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(pending.data),
        });
      const body = await response.json() as { detail?: string };
      if (!response.ok) throw new Error(body.detail || "Action not permitted.");
      setPending(null);
      setEditing(null);
      await reload();
      toast.success("Connection " + (pending.type === "delete" ? "deleted." : "updated."));
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="hs-support-workspace">
      <button type="button" className="hs-support-back" onClick={onBack}>
        ← Back to chat
      </button>
      <h3>Incoming connections</h3>
      <p>Review connections in this project. Changes require your explicit confirmation.</p>
      <p className="hs-support-private-note">
        Provider secrets entered in the form go directly to the connection API, not to the AI.
      </p>
      <h4>Existing connections</h4>
      {loading ? <p>Loading…</p> : sources.length === 0
        ? <p>No incoming connections yet.</p>
        : <ul className="hs-support-source-list">
          {sources.map((source) => (
            <li key={source.id}>
              <div><strong>{source.name}</strong>
                <small>{source.provider} · {source.routing} ·
                  {source.is_active ? " Active" : " Inactive"}</small>
              </div>
              <div className="hs-support-inline-actions">
                <button type="button" disabled={busy}
                  onClick={() => beginEdit(source)}>Edit</button>
                <button type="button" disabled={busy}
                  onClick={() => setPending({ type: "delete", id: source.id })}>Delete</button>
              </div>
            </li>
          ))}
        </ul>
      }
      {editing && (
        <form className="hs-support-action-form" onSubmit={reviewUpdate}>
          <h4>Edit connection</h4>
          <label>Name<input required value={editName} maxLength={120}
            onChange={(event) => setEditName(event.target.value)} /></label>
          <label>Reference field<input value={editPath} maxLength={160}
            onChange={(event) => setEditPath(event.target.value)} /></label>
          <label className="hs-support-checkbox">
            <input type="checkbox" checked={editActive}
              onChange={(event) => setEditActive(event.target.checked)} />
            Connection active
          </label>
          <div className="hs-support-inline-actions">
            <button type="submit" disabled={busy}>Review update</button>
            <button type="button" onClick={() => setEditing(null)}>Cancel</button>
          </div>
        </form>
      )}
      <SupportCreateConnection base={base}
        onCreated={reload} />
      {pending && (
        <div className="hs-support-action-review" role="group" aria-label="Confirm connection action">
          <strong>{pending.type === "delete" ? "Delete connection permanently?" :
            "Apply connection changes?"}</strong>
          {pending.type === "delete" ? (
            <p>Deleting removes the connection and its routing rules. Connections with
              delivery history must be deactivated instead.</p>
          ) : (
            <p>{pending.data.name} · {pending.data.is_active ? "Active" : "Inactive"}</p>
          )}
          <div className="hs-support-inline-actions">
            <button type="button" disabled={busy}
              onClick={() => void confirm()}>
              {busy ? "Saving…" : "Confirm " + pending.type}
            </button>
            <button type="button" disabled={busy}
              onClick={() => setPending(null)}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}
