"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { LiveAccountMfa } from "./live-account-mfa";
import { isPublicAccountId } from "@/lib/account-profile";
import { DeliverySecurityCard } from "./security-section";
import { liveRequest } from "./live-dashboard-api";
import { TestingResourceExperience } from "./testing-resource-experience";

type Workspace = {account_id: string; account_name: string; role: string};
type Project = {id: string; name: string; account_id: string; role: string; environment: "testing"; is_active: true};
type Receipt = {id: string; submitted_at: string; expires_at: string};
const endpoint = "/api/dashboard/testing";
const requireReauth = (error: unknown) => {
  if (error && typeof error === "object" && "status" in error && error.status === 401) {
    // Clear scoped client state completely before reauthentication.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/login");
    return true;
  }
  return false;
};
const card = "rounded-xl bg-[#111113] border border-zinc-800/90 p-4 sm:p-5 space-y-3";
const input = "rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs";
const primary = "rounded-lg bg-indigo-600 px-3 py-2 text-xs font-medium disabled:opacity-50";

export function useManagedTesting(enabled: boolean, memberships: Workspace[]) {
  const [workspaceId, setWorkspace] = useState("");
  const workspace = enabled && (memberships.find(row => row.account_id === workspaceId) ?? memberships[0]) || null;
  const key = workspace?.account_id;
  const [snapshot, setSnapshot] = useState<{ scope: string; projects: Project[]; limit: number | null; status: "ready" | "error" }>();
  const [selected, setSelected] = useState<{scope:string; id:string} | null>(null);
  // Only persist the ID of a verified Testing project, not resource data,
  // credentials, or a preview inventory. Always revalidate after reload.
  const selectionKey = key ? "hookstride.dashboard.testing.selected." + key : null;
  function select(id: string) {
    if (!key) return;
    setSelected({scope:key,id});
    try { if (selectionKey) sessionStorage.setItem(selectionKey,id); } catch {}
  }
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    liveRequest(endpoint + "?workspace=" + encodeURIComponent(key), { signal: controller.signal })
      .then((data: { projects: Project[]; limit: number }) => {
        if (controller.signal.aborted) return;
        if (!Number.isSafeInteger(data.limit) || data.limit < 1 || !Array.isArray(data.projects) || data.projects.some(project =>
          project.account_id !== key || project.environment !== "testing" || project.is_active !== true))
          throw new Error("Invalid Testing inventory");
        setSnapshot({ scope: key, projects: data.projects, limit: data.limit, status: "ready" });
        if (selectionKey) {
          try {
            const remembered = sessionStorage.getItem(selectionKey);
            if (remembered && data.projects.some(project => project.id === remembered))
              setSelected(previous => previous?.scope === key ? previous : {scope:key,id:remembered});
          } catch {}
        }
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted && !requireReauth(error))
          setSnapshot(previous => previous?.scope === key && previous.status === "ready" &&
            ![403, 404, 410].includes((error as {status?:number})?.status ?? 0)
            ? previous : { scope: key, projects: [], limit: null, status: "error" });
      });
    return () => controller.abort();
  }, [key, selectionKey, version]);
  const projects = snapshot?.scope === key ? snapshot?.projects ?? [] : [];
  const project = projects.find(row => selected && selected.scope === key && row.id === selected.id) ?? projects[0] ?? null;
  return {
    workspace, memberships, setWorkspace, projects, project, select,
    limit: snapshot?.scope === key ? snapshot?.limit ?? null : null,
    status: !key ? "empty" : snapshot && snapshot.scope === key ? snapshot.status : "loading",
    refresh: () => setVersion(value => value + 1),
  };
}

type State = ReturnType<typeof useManagedTesting>;

function mutate(workspace: string, payload: Record<string, string>) {
  return liveRequest(endpoint, {
    method: "POST", body: JSON.stringify({ workspace_id: workspace, ...payload }),
  });
}

function ProjectEditor({ state }: {state: State}) {
  const [name, setName] = useState("");
  const [edit, setEdit] = useState<{id: string; action: "rename_project" | "delete_project"}>();
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const [notice, setNotice] = useState("");
  const manageable = ["owner", "admin"].includes(state.workspace?.role ?? "");
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!manageable || pending.current || !state.workspace) return;
    const action = edit?.action ?? "create_project";
    if (!edit && (state.limit === null || state.projects.length >= state.limit)) return;
    pending.current = true;
    setBusy(true);
    setNotice("");
    try {
      const result = await mutate(state.workspace.account_id, {
        action, name, ...(edit ? { project_id: edit.id } : {}),
      });
      if (action === "create_project" && result?.id) state.select(result.id);
      setName("");
      setEdit(undefined);
      state.refresh();
    } catch (error) {
      if (!requireReauth(error)) setNotice("The change could not be confirmed. Refresh projects before retrying.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }
  return <section className={card}>
    <div>
      <h2 className="text-sm font-semibold">Workspace Projects ({state.projects.length} / {state.limit ?? "—"})</h2>
      <p className="text-xs text-zinc-400">Projects in Testing are separate from Production.</p>
    </div>
    {!state.projects.length && <p className="text-xs text-zinc-400">No Testing projects yet.</p>}
    <div className="grid gap-3 sm:grid-cols-2">
      {state.projects.map(project => <div className={card} key={project.id}>
        <button type="button" className="text-left text-sm font-medium" onClick={() => state.select(project.id)}>
          {project.name}
          {state.project?.id === project.id && <span className="ml-2 text-amber-300 text-xs">Active</span>}
        </button>
        <p className="font-mono text-[11px] break-all text-zinc-400">{project.id}</p>
        {manageable && <div className="flex flex-wrap gap-2">
          <button type="button" disabled={busy} className={input} onClick={() => {
            setEdit({ id: project.id, action: "rename_project" }); setName(project.name);
          }}>Rename {project.name}</button>
          <button type="button" disabled={busy} className={input} onClick={() => {
            setEdit({ id: project.id, action: "delete_project" }); setName("");
          }}>Delete {project.name}</button>
        </div>}
      </div>)}
    </div>
    {manageable && <form className="flex flex-wrap items-end gap-2" onSubmit={save}>
      <label className="grid gap-1 text-xs">
        {edit?.action === "delete_project" ? "Type the Testing project name to delete" : "Project name"}
        <input className={input} value={name} onChange={event => setName(event.target.value)}
          required maxLength={100} disabled={busy} />
      </label>
      <button disabled={busy || (!edit && (state.limit === null || state.projects.length >= state.limit))} className={primary}>
        {edit?.action === "delete_project" ? "Confirm deletion" : edit ? "Save name" : "New Project"}
      </button>
      {edit && <button type="button" className={input} disabled={busy} onClick={() => {
        setEdit(undefined); setName("");
      }}>Cancel</button>}
    </form>}
    {notice && <p role="alert" className="text-xs text-rose-300">{notice}</p>}
    <button type="button" className="text-xs text-indigo-300" onClick={state.refresh}>Refresh projects</button>
  </section>;
}

function Simulations({ workspace, project, studio }: {workspace: string; project: Project; studio: boolean}) {
  const [rows, setRows] = useState<Receipt[]>([]);
  const [after, setAfter] = useState("");
  const [cursor, setCursor] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(true);
  const [historyFailed, setHistoryFailed] = useState(false);
  const [version, setVersion] = useState(0);
  const [sending, setSending] = useState(false);
  const request = useRef("");
  const pending = useRef(false);
  const requestKey = "hookstride.dashboard.testing.pending-simulation." + workspace + "." + project.id;
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ workspace, project: project.id, section: "simulations",
      ...(after ? { after } : {}) });
    liveRequest(endpoint + "?" + params, { signal: controller.signal })
      .then((data: { results: Receipt[]; next_after: string | null }) => {
        if (controller.signal.aborted) return;
        setRows(data.results.filter(row => Date.parse(row.expires_at) > Date.now()));
        setCursor(data.next_after);
        setHistoryFailed(false);
        setLoading(false);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || requireReauth(error)) return;
        setRows([]);
        setCursor(null);
        setLoading(false);
        setHistoryFailed(true);
      });
    return () => controller.abort();
  }, [after, project.id, version, workspace]);
  useEffect(() => {
    if (!rows.length) return;
    const expiry = Math.min(...rows.map(row => Date.parse(row.expires_at)));
    const timer = setTimeout(() =>
      setRows(previous => previous.filter(row => Date.parse(row.expires_at) > Date.now())),
    Math.max(1, expiry - Date.now() + 1));
    return () => clearTimeout(timer);
  }, [rows]);
  async function submit() {
    if (pending.current) return;
    pending.current = true;
    setSending(true);
    setNotice("");
    if (!request.current) {
      try {
        const prior = sessionStorage.getItem(requestKey);
        if (prior && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(prior)) request.current = prior;
      } catch {}
      request.current ||= crypto.randomUUID();
      try { sessionStorage.setItem(requestKey,request.current); } catch {}
    }
    try {
      const result = await mutate(workspace, {
        action: "simulate", project_id: project.id, request_id: request.current,
      });
      if (result?.status !== "simulated") throw new Error("Unconfirmed");
      request.current = "";
      try { sessionStorage.removeItem(requestKey); } catch {}
      setNotice("Simulation recorded. No webhook was sent.");
      setAfter("");
      setLoading(true);
      setVersion(value => value + 1);
    } catch (error) {
      if (!requireReauth(error)) setNotice("The simulation could not be confirmed. No live delivery was attempted.");
    } finally {
      pending.current = false;
      setSending(false);
    }
  }
  return <section className={card}>
    <h2 className="text-sm font-semibold">{studio ? "Test Webhook Studio" : "Testing simulation history"}</h2>
    <p className="text-xs text-zinc-400">Simulation metadata is kept for 48 hours. No external requests are sent.</p>
    {studio && ["owner", "admin", "developer"].includes(project.role) &&
      <button type="button" className={primary} disabled={sending} onClick={() => void submit()}>Record simulation</button>}
    {notice && <p className="text-xs text-zinc-300" role="status">{notice}</p>}
    {loading ? <p className="text-xs" role="status">Loading Testing history…</p> :
      historyFailed ? <div className="text-xs" role="status">
        Testing history is unavailable.{" "}
        <button type="button" className="text-indigo-300" onClick={() => {
          setLoading(true); setAfter(""); setVersion(value => value + 1);
        }}>Retry history</button>
      </div> :
      rows.length ? <ul className="space-y-2">{rows.map(row => <li key={row.id} className="flex flex-wrap gap-3 text-xs">
        <span className="text-amber-300">Simulated</span>
        <span className="font-mono break-all">{row.id}</span>
        <time dateTime={row.submitted_at}>{new Date(row.submitted_at).toLocaleString()}</time>
      </li>)}</ul> : <p className="text-xs text-zinc-400">No simulations in this window.</p>}
    {cursor && <button type="button" className={input} onClick={() => {
      setLoading(true); setAfter(cursor);
    }}>Next page</button>}
    {after && <button type="button" className={input} onClick={() => {
      setLoading(true); setAfter("");
    }}>Back to first page</button>}
  </section>;
}

export function ManagedTestingContent({ state, nav, navTitle, inventoryLoading, onNavigate, accountActor, authenticationMethod }: {
  state: State; nav: string; navTitle: string; inventoryLoading: boolean; onNavigate: (nav: string) => void;
  accountActor?: string | null; authenticationMethod?: string | null;
}) {
  const actor = isPublicAccountId(accountActor) ? accountActor.toLowerCase() : null;
  const method = ["Email code", "Google OAuth", "Password", "SAML SSO"].includes(authenticationMethod ?? "")
    ? authenticationMethod : "Not reported";
  return <>
    {state.memberships.length > 1 && <label className="grid gap-1 max-w-xs text-xs">Testing workspace
      <select className={input} value={state.workspace?.account_id ?? ""} onChange={e => state.setWorkspace(e.target.value)}>
        {state.memberships.map(row => <option key={row.account_id} value={row.account_id}>{row.account_name}</option>)}
      </select>
    </label>}
    {nav === "billing" && <section className={card}>
      <h2 className="text-sm font-semibold">Billing in Testing</h2>
      <p className="text-xs text-zinc-400">Testing does not initiate payments or consume Production event credits.</p>
      <a className="text-xs text-indigo-300 underline" href="/dashboard?mode=production&section=billing">Open Production Billing</a>
    </section>}
    {nav !== "billing" && (inventoryLoading || state.status === "loading" ? <p className={card} role="status">Loading Testing projects…</p> :
      state.status !== "ready" ? <div className={card} role="status">
        <p>Testing is unavailable for this workspace.</p>
        {state.workspace && <button type="button" className="text-xs text-indigo-300" onClick={state.refresh}>Retry</button>}
      </div> :
      nav === "projects" ? <ProjectEditor key={state.workspace?.account_id} state={state}/> :
      state.project && state.workspace ? <TestingResourceExperience key={state.workspace.account_id+":"+state.project.id+":"+state.project.role+":"+(actor??"view-only")}
        workspace={state.workspace.account_id} project={state.project.id} role={state.project.role} actor={actor} nav={nav}
        fallback={["overview", "logs", "test-studio"].includes(nav) ?
          <Simulations key={state.project.id} workspace={state.workspace.account_id}
            project={state.project} studio={nav === "test-studio"}/> :
          <section className={card}><h2 className="text-sm font-semibold">{navTitle}</h2>
            <p className="text-xs text-zinc-400">This feature is unavailable in Testing.</p></section>}
      /> :
      <section className={card}><p>No Testing projects yet.</p>
        <button type="button" className={primary} onClick={() => onNavigate("projects")}>Open Projects Settings</button>
      </section>)}
    {nav === "security" && <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
      <section className={card}>
        <h2 className="text-sm font-semibold">Authentication &amp; MFA</h2>
        <p className="text-xs text-zinc-400">Authenticator settings apply to your account in both modes.</p>
        <LiveAccountMfa />
        <div className="flex items-center justify-between gap-3 py-2 text-xs">
          <span className="text-zinc-300">Current sign-in method</span>
          <span className="font-mono text-zinc-300">{method}</span>
        </div>
      </section>
      <DeliverySecurityCard live={false} authenticated={true} projectId={null} />
    </div>}
  </>;
}
