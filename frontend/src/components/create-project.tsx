"use client";

import toast from "react-hot-toast";

import { type FormEvent, useEffect, useRef, useState } from "react";
import { SettingsDialog } from "@/components/settings-dialog";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";
import { useRouter } from "next/navigation";

import { parseProjectAllowance, projectAllowanceText, selectedWorkspace } from "@/lib/project-allowance";
import { boundedBackendRead } from "@/lib/bounded-backend-read";

type Workspace = { account_id: string; account_name: string; role: string; can_create_project?: boolean; project_allowance?: unknown };

export function CreateProject({ workspaces }: { workspaces: Workspace[] }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [account, setAccount] = useState(workspaces[0]?.account_id ?? "");

  const [starter, setStarter] = useState<{id:string;key:string} | null>(null);
  const [busy, setBusy] = useState(false);
  const [unconfirmed, setUnconfirmed] = useState(false);
  const pending = useRef(false);
  const finalized = useRef(false);
  useEffect(() => {
    const sync = () => { if (location.hash === "#new-project") setOpen(true); };
    const activate = (event: MouseEvent) => {
      if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      if (event.target instanceof Element && event.target.closest('a[href="#new-project"]')) {
        event.preventDefault();
        setOpen(true);
      }
    };
    const frame = requestAnimationFrame(sync);
    window.addEventListener("hashchange", sync);
    document.addEventListener("click", activate);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("hashchange", sync);
      document.removeEventListener("click", activate);
    };
  }, []);

  function clearHash() {
    if (location.hash === "#new-project") history.replaceState(history.state, "", location.pathname + location.search);
  }

  function close() {
    if (pending.current) return;
    clearHash();
    setOpen(false);
    if (!unconfirmed) {
      setName("");
      setAccount(workspaces[0]?.account_id ?? "");
    }
  }

  function goToProject(id: string, keys = false) {
    clearHash();
    setOpen(false);
    router.push("/dashboard/projects/" + id + (keys ? "/settings?tab=keys" : ""));
    router.refresh();
  }
  const selected = selectedWorkspace(workspaces, account);
  const selectedAccount = selected?.account_id ?? "";
  const allowance = parseProjectAllowance(selected?.project_allowance);
  const blocked = !selected || selected.can_create_project === false || allowance?.remaining_project_slots === 0;
  if (!workspaces.length) return null;
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || finalized.current || blocked || unconfirmed || !name.trim()) return;
    pending.current = true;
    setBusy(true);

    try {
      const response = await boundedBackendRead<{ id?: string; initial_api_key?: string }>(signal => fetch("/api/control/projects", {
        signal,
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: selectedAccount, name: name.trim() }),
      }), response => response.json(), 10000);
      if (response && [400, 401, 403, 404, 409, 429].includes(response.status)) {
        toast.error(response.status === 403 ? "Project creation is not permitted or your workspace has reached its limit." : "Could not create project. Check your workspace and project name.");
        router.refresh();
        return;
      }
      const data = response?.data;
      if (!response?.ok || typeof data?.id !== "string" ||
          !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(data.id)) throw new Error("unconfirmed");
      finalized.current = true;
      if (typeof data.initial_api_key === "string" && data.initial_api_key) {
        setStarter({id:data.id,key:data.initial_api_key});
        return;
      }
      goToProject(data.id);
    } catch {
      finalized.current = true;
      setUnconfirmed(true);
      toast.error("Project creation could not be confirmed. Reload projects before retrying.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }
  if (starter) return <OneTimeSecretModal secret={starter.key} title="Save your default API key"
    description="Your project is ready. This key is shown only once; store it securely." copyLabel="Copy API key"
    onDone={() => { goToProject(starter.id, true); setStarter(null); }} />;
  if (!open) return null;
  return <SettingsDialog title="Create Application Project" busy={busy} onClose={close}>
    <form className="space-y-3" onSubmit={submit}>
      <p>Use a workspace you already have. You don’t need to create a new workspace to add another project.</p>
      <label className="workspace-field">Project Display Name
        <input value={name} disabled={busy || unconfirmed} maxLength={120} placeholder="e.g. Checkout Core EU"
          required onChange={event => setName(event.target.value)} />
      </label>
      <label className="workspace-field">Workspace
        <select required disabled={busy || unconfirmed} value={selectedAccount} onChange={event => setAccount(event.target.value)}>
          {workspaces.map(workspace => <option key={workspace.account_id} value={workspace.account_id}>{workspace.account_name}</option>)}
        </select>
      </label>
      <label className="workspace-field">Environment Label
        <select disabled aria-describedby="live-environment-label"><option>Unavailable</option></select>
      </label>
      <p id="live-environment-label" className="workspace-muted">Custom environment labels are only available in Test Mode.</p>
      {allowance && <p className="workspace-muted" role="status">{projectAllowanceText(allowance)}</p>}
      {unconfirmed && <p role="alert">Creation unconfirmed. <button type="button" className="workspace-back" onClick={() => window.location.reload()}>Reload projects</button> before trying again.</p>}
      <div className="workspace-actions justify-end">
        <button disabled={busy} type="button" className="workspace-button workspace-button-alt" onClick={close}>Cancel</button>
        <button disabled={busy || blocked || unconfirmed || !name.trim()} type="submit" className="workspace-button">
          {busy ? "Creating…" : "Provision Project"}
        </button>
      </div>
    </form>
  </SettingsDialog>;
}
