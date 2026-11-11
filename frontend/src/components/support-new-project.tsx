"use client";

import { useEffect, useState, type FormEvent } from "react";

type Workspace = { id: string; name: string; role: string };
export function SupportNewProject({ onCreated, onBack }: {
  onCreated: (id: string) => void; onBack: () => void;
}) {
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [account, setAccount] = useState("");
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [review, setReview] = useState<{ id: string; payload: Record<string, string>; workspace: string; slug: string } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    void fetch("/api/support/workspaces", { cache: "no-store", signal: controller.signal }).then(async response => {
      const data = await response.json();
      if (!response.ok) throw new Error("Sign in with permission to create projects in a workspace.");
      if (!controller.signal.aborted) setWorkspaces(Array.isArray(data.workspaces) ? data.workspaces : []);
    }).catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Workspaces are unavailable."); });
    return () => controller.abort();
  }, []);
  function reset() { setReview(null); setError(""); }
  async function preview(event: FormEvent) {
    event.preventDefault(); setBusy(true); reset();
    try {
      const payload = { account_id: account, name, slug };
      const response = await fetch("/api/support/project-actions/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ project_id: null, action: "project.create", payload }) });
      const data = await response.json();
      if (!response.ok) throw new Error("Could not preview project creation. Check your role and project slug.");
      setReview({ id: data.approval_id, payload, workspace: data.preview.workspace, slug: data.preview.slug });
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not preview project."); }
    finally { setBusy(false); }
  }
  async function confirm() {
    if (!review) return;
    setBusy(true); setError("");
    try {
      const response = await fetch("/api/support/project-actions/confirm", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ project_id: null, action: "project.create", payload: review.payload, approval_id: review.id }) });
      const data = await response.json();
      if (!response.ok) throw new Error("Project was not created. Refresh and review again.");
      setReview(null); onCreated(String(data.result.id));
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Project creation failed."); }
    finally { setBusy(false); }
  }
  return <section className="hs-support-project-view" aria-label="Create a project in Support">
    <button type="button" className="hs-support-back" disabled={busy} onClick={onBack}>← Back</button>
    <h3>Create a project</h3><p>Choose a workspace you administer. New projects start on Free; no purchase is made.</p>
    <form className="hs-support-destination-form" onSubmit={preview}>
      <fieldset disabled={busy} style={{ border: 0, minWidth: 0, padding: 0 }}>
        <label>Workspace<select aria-label="Workspace" required value={account} onChange={e => { setAccount(e.target.value); reset(); }}><option value="">Choose a workspace…</option>{workspaces.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}</select></label>
        <label>New project name<input required maxLength={120} value={name} onChange={e => { setName(e.target.value); reset(); }} /></label>
        <label>New project slug (optional)<input maxLength={80} value={slug} onChange={e => { setSlug(e.target.value); reset(); }} /></label>
        <button type="submit" className="hs-support-primary">Review project creation</button>
      </fieldset>
    </form>
    {review && <div className="hs-support-destination-review"><p>Create <strong>{review.payload.name}</strong> in <strong>{review.workspace}</strong>, slug <strong>{review.slug}</strong>, on Free?</p><button type="button" className="hs-support-primary" disabled={busy} onClick={() => void confirm()}>Confirm project creation</button></div>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
