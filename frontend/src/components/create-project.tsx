"use client";

import toast from "react-hot-toast";

import { FormEvent, useRef, useState } from "react";
import { useRouter } from "next/navigation";

import { parseProjectAllowance, projectAllowanceText, selectedWorkspace } from "@/lib/project-allowance";
import { boundedBackendRead } from "@/lib/bounded-backend-read";

type Workspace = { account_id: string; account_name: string; role: string; can_create_project?: boolean; project_allowance?: unknown };

export function CreateProject({ workspaces }: { workspaces: Workspace[] }) {
  const router = useRouter();
  const [name, setName] = useState("");
  const [account, setAccount] = useState(workspaces[0]?.account_id ?? "");

  const [busy, setBusy] = useState(false);
  const [unconfirmed, setUnconfirmed] = useState(false);
  const pending = useRef(false);
  const selected = selectedWorkspace(workspaces, account);
  const selectedAccount = selected?.account_id ?? "";
  const allowance = parseProjectAllowance(selected?.project_allowance);
  const blocked = !selected || selected.can_create_project === false || allowance?.remaining_project_slots === 0;
  if (!workspaces.length) return null;
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || blocked || unconfirmed) return;
    pending.current = true;
    setBusy(true);

    try {
      const response = await boundedBackendRead<{ id?: string }>(signal => fetch("/api/control/projects", {
        signal,
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: selectedAccount, name }),
      }), response => response.json(), 10000);
      if (response && [400, 401, 403, 404, 409, 429].includes(response.status)) {
        toast.error(response.status === 403 ? "Project creation is not permitted or your workspace has reached its limit." : "Could not create project. Check your workspace and project name.");
        router.refresh();
        return;
      }
      const data = response?.data;
      if (!response?.ok || typeof data?.id !== "string" ||
          !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(data.id)) throw new Error("unconfirmed");
      router.push("/dashboard/projects/" + data.id);
      router.refresh();
    } catch {
      setUnconfirmed(true);
      toast.error("Project creation could not be confirmed. Reload projects before retrying.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }
  return (
    <section
      className="workspace-card"
      aria-labelledby="create-project-heading"
    >
      <div className="workspace-card-head">
        <div>
          <h2 id="create-project-heading">Create project</h2>
          <p>Create a project in a workspace you administer.</p>
        </div>
        <span className="workspace-badge">Project isolation</span>
      </div>

      <form onSubmit={submit}>
        <div className="workspace-form-grid">
          <label className="workspace-field">
            <span>Workspace</span>
            <select
              required
              disabled={busy || unconfirmed}
              value={selectedAccount}
              onChange={(event) => setAccount(event.target.value)}
            >
              {workspaces.map((w) => (
                <option key={w.account_id} value={w.account_id}>
                  {w.account_name}
                </option>
              ))}
            </select>
          </label>
          <label className="workspace-field">
            <span>Project name</span>
            <input
              value={name}
              disabled={busy || unconfirmed}
              maxLength={120}
              placeholder="Staging"
              required
              onChange={(event) => setName(event.target.value)}
            />
          </label>
        </div>
        {allowance && <p className="workspace-muted" role="status">{projectAllowanceText(allowance)}</p>}
        {unconfirmed && <p role="alert">Creation unconfirmed. <button type="button" className="workspace-back" onClick={() => window.location.reload()}>Reload projects</button> before trying again.</p>}
        <div className="workspace-actions">
          <button disabled={busy || blocked || unconfirmed} type="submit" className="workspace-button">
            {busy ? "Creating…" : "Create project →"}
          </button>
        </div>
      </form>
    </section>
  );
}
