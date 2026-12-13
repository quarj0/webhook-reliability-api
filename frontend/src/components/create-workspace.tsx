"use client";

import { useRef, useState, type FormEvent } from "react";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";
import { useRouter } from "next/navigation";
import { boundedBackendRead } from "@/lib/bounded-backend-read";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export function CreateWorkspace({ initial = false }: { initial?: boolean } = {}) {
  const router = useRouter();
  const [name, setName] = useState("");
  const [starter, setStarter] = useState<{id:string;key:string} | null>(null);
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef(false);
  const requestId = useRef<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || !name.trim() || starter) return;
    pending.current = true;
    setBusy(true);
    setError("");

    try {
      requestId.current ??= crypto.randomUUID();
      const response = await boundedBackendRead<{ project_id?: unknown; code?: unknown; initial_api_key?: unknown }>(
        signal => fetch("/api/control/workspaces", {
          signal,
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: name.trim(), request_id: requestId.current }),
        }),
        upstream => upstream.json(), 10000, true,
      );
      if (!response?.ok) {
        const status = response?.status;
        const code = response?.data?.code;
        if (status && [400, 401, 403, 404, 409, 429].includes(status)) {
          requestId.current = null;
          setUncertain(false);
          setError(
            code === "WORKSPACE_LIMIT" ? "You already own a workspace. Delete it before creating another." :
            code === "WORKSPACE_CREATION_LIMIT" ? "You’ve reached the workspace creation limit for the past 30 days." :
            status === 401 || status === 403 ? "Sign in again to create a workspace." :
            status === 429 ? "Too many requests. Try again shortly." :
            status === 404 ? "Workspace creation isn’t available right now." :
            "The workspace could not be created. Check the name and try again.",
          );
          return;
        }
        throw new Error("Unconfirmed");
      }
      const project = response.data?.project_id;
      if (typeof project !== "string" || !uuid.test(project)) throw new Error("Unconfirmed");
      if (typeof response.data?.initial_api_key === "string" && response.data.initial_api_key) {
        setStarter({id:project,key:response.data.initial_api_key});return;
      }
      router.push("/dashboard/projects/" + project);
      router.refresh();
    } catch {
      setUncertain(true);
      setError("Creation could not be confirmed. Retry the same request to avoid creating a duplicate.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  const form = (
    <form onSubmit={submit}>
      {starter && <OneTimeSecretModal secret={starter.key} title="Save your default API key" description="This key is shown only once; store it securely." copyLabel="Copy API key" onDone={()=>{const id=starter.id;setStarter(null);router.push("/dashboard/projects/"+id+"/settings?tab=keys");router.refresh();}}/>}
      <p className="workspace-muted">
        Your workspace starts on Free and includes a starter project named{" "}
        <strong>Default</strong>. The name you enter is for the workspace.
      </p>
      <label className="workspace-field">
        <span>Workspace name</span>
        <input
          disabled={busy || uncertain}
          maxLength={120}
          required
          value={name}
          onChange={event => setName(event.target.value)}
        />
      </label>
      {error && <p role="alert">{error}</p>}
      <div className="workspace-actions">
        <button className="workspace-button" disabled={busy || !name.trim() || Boolean(starter)} type="submit">
          {busy ? "Creating…" : uncertain ? "Retry creation" : "Create workspace"}
        </button>
      </div>
    </form>
  );

  return initial ? (
    <section className="workspace-card mb-4" id="new-workspace" aria-labelledby="first-workspace-title">
      <h2 id="first-workspace-title">Create your first workspace</h2>
      {form}
    </section>
  ) : (
    <details className="workspace-card mb-4" id="new-workspace">
      <summary>Create another workspace</summary>
      {form}
    </details>
  );
}
