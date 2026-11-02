"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";

type Workspace = { account_id: string; account_name: string; role: string };

export function CreateProject({ workspaces }: { workspaces: Workspace[] }) {
  const router = useRouter();
  const [name, setName] = useState("");
  const [account, setAccount] = useState(workspaces[0]?.account_id ?? "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  if (!workspaces.length) return null;
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      const response = await fetch("/api/control/projects", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: account, name }),
      });
      const data = await response.json() as { id?: string; detail?: string; name?: string[] };
      if (!response.ok || !data.id) {
        setError(data.detail || data.name?.join(", ") || "Could not create project.");
        return;
      }
      router.push("/dashboard/projects/" + data.id);
      router.refresh();
    } catch { setError("Project service unavailable."); }
    finally { setBusy(false); }
  }
  return <section className="panel mb-8 p-5">
    <h2 className="mb-4 text-lg font-semibold">Create project</h2>
    {error && <p role="alert" className="error mb-4">{error}</p>}
    <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
      <label className="min-w-48 flex-1"><span className="mb-2 block text-sm muted">Workspace</span>
        <select className="field" value={account} onChange={event=>setAccount(event.target.value)}>
          {workspaces.map(w=><option key={w.account_id} value={w.account_id}>{w.account_name}</option>)}
        </select></label>
      <label className="min-w-56 flex-1"><span className="mb-2 block text-sm muted">Project name</span>
        <input className="field" value={name} maxLength={120} placeholder="Staging" required onChange={event=>setName(event.target.value)} /></label>
      <button disabled={busy} className="btn">{busy?"Creating…":"Create project"}</button>
    </form>
  </section>;
}
