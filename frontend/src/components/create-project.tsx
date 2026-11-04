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
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/control/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: account, name }),
      });
      const data = (await response.json()) as {
        id?: string;
        detail?: string;
        name?: string[];
      };
      if (!response.ok || !data.id) {
        setError(
          data.detail || data.name?.join(", ") || "Could not create project.",
        );
        return;
      }
      router.push("/dashboard/projects/" + data.id);
      router.refresh();
    } catch {
      setError("Project service unavailable.");
    } finally {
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
          <p>
            Create another independent project inside a workspace you
            administer.
          </p>
        </div>
        <span className="workspace-badge">Project isolation</span>
      </div>
      {error && (
        <p role="alert" className="inline-error">
          {error}
        </p>
      )}
      <form onSubmit={submit}>
        <div className="workspace-form-grid">
          <label className="workspace-field">
            <span>Workspace</span>
            <select
              required
              value={account}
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
              maxLength={120}
              placeholder="Staging"
              required
              onChange={(event) => setName(event.target.value)}
            />
          </label>
        </div>
        <div className="workspace-actions">
          <button disabled={busy} type="submit" className="workspace-button">
            {busy ? "Creating…" : "Create project →"}
          </button>
        </div>
      </form>
    </section>
  );
}
