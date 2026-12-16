import Link from "next/link";
import { redirect } from "next/navigation";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import { readDeliveryMetrics } from "@/lib/delivery-metrics";
import type { ReactNode } from "react";
import "@/components/new-dashboard/dashboard.css";

export const metadata = { title: "Live Dashboard", robots: { index: false, follow: false } };
export const dynamic = "force-dynamic";

type Row = Record<string, unknown>;
type Read = { status: number; data: unknown };
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const isRow = (v: unknown): v is Row => !!v && typeof v === "object" && !Array.isArray(v);
const str = (v: unknown) => typeof v === "string" && v.length ? v : "—";
const count = (v: unknown) => typeof v === "number" && Number.isFinite(v) && v >= 0 ? v.toLocaleString() : "—";
const card = "rounded-xl border border-zinc-800 bg-[#111113] p-4 space-y-2";
const nav = [
  ["overview", "Overview"], ["logs", "Delivery Inspector"], ["destinations", "Destinations"],
  ["projects", "Projects"], ["workspace", "Workspace & Team"], ["security", "API Keys & Security"],
  ["billing", "Billing & Quota"], ["account", "Account Settings"],
] as const;
const pending = ["DLQ & Auto-Replay", "Test Webhook Studio", "Inbound Sources", "Routing & Transforms", "Customer Portal", "Alerts & Issues", "Support & Docs"];

async function read(token: string, path: string): Promise<Read> {
  try {
    const response = await djangoFetch(path, { signal: AbortSignal.timeout(5000) }, token);
    if (!response.ok) return { status: response.status, data: null };
    return { status: response.status, data: await response.json() };
  } catch {
    return { status: 503, data: null };
  }
}

function rows(value: unknown): Row[] | null {
  const items = Array.isArray(value) ? value : isRow(value) ? value.results : null;
  return Array.isArray(items) && items.every(isRow) ? items : null;
}

function Notice({ children }: { children: ReactNode }) {
  return <p role="alert" className="rounded-xl border border-zinc-700 bg-[#111113] p-4 text-sm text-zinc-300">{children}</p>;
}

function DataCard({ label, value }: { label: string; value: ReactNode }) {
  return <div className={card}><h3 className="text-xs text-zinc-400">{label}</h3><p className="text-lg font-semibold break-words">{value}</p></div>;
}

export default async function LiveDashboard({ searchParams }: { searchParams: Promise<{ project?: string; section?: string }> }) {
  const token = await sessionToken();
  if (!token) redirect("/login");
  const query = await searchParams;
  const section = nav.some(([id]) => id === query.section) ? query.section : "overview";
  const [profile, inventory] = await Promise.all([
    read(token, "/control/v2/me/"),
    read(token, "/control/v2/projects/?environment=production"),
  ]);
  if (profile.status === 401 || inventory.status === 401) redirect("/login");
  const user = isRow(profile.data) && isRow(profile.data.user) ? profile.data.user : null;
  const memberships = isRow(profile.data) ? rows(profile.data.memberships) : null;
  const items = rows(inventory.data);
  // Never render an unqualified, malformed, or Testing project as Production.
  // A server-side authorized inventory is the only source of selectable IDs.
  const validInventory = items !== null && items.every(p =>
    typeof p.id === "string" && uuid.test(p.id) && p.environment === "production" &&
    typeof p.account_id === "string" && uuid.test(p.account_id) &&
    typeof p.name === "string" && p.is_active === true);
  const ready = user !== null && memberships !== null && validInventory;
  const projects = ready && items ? items.filter(p => memberships.some(m => m.account_id === p.account_id)) : [];
  const selected = query.project === undefined ? projects[0] : projects.find(p => p.id === query.project);
  const projectId = typeof selected?.id === "string" ? selected.id : null;
  const href = (tab: string, id = projectId) => "/dashboard/live?section=" + encodeURIComponent(tab) + (id ? "&project=" + encodeURIComponent(id) : "");
  const root = projectId ? "/control/v2/projects/" + projectId + "/" : null;
  let data: Read | null = null;
  let catalog: Read | null = null;
  let metrics = null;
  if (root && ready) {
    if (section === "overview") {
      const [usage, response] = await Promise.all([
        read(token, root + "usage/"),
        djangoFetch(root + "delivery-metrics/?days=1", { signal: AbortSignal.timeout(5000) }, token).catch(() => null),
      ]);
      if (usage.status === 401 || response?.status === 401) redirect("/login");
      data = usage;
      metrics = await readDeliveryMetrics(response);
    } else if (section === "logs") data = await read(token, root + "events/?page_size=25");
    else if (section === "destinations") data = await read(token, root + "destinations/");
    else if (section === "security") [data, catalog] = await Promise.all([read(token, root + "api-keys/"), read(token, root + "api-keys/scopes/")]);
    else if (section === "billing") data = await read(token, root + "usage/");
    if (data?.status === 401 || catalog?.status === 401) redirect("/login");
  }
  const list = rows(data?.data);
  const allowance = isRow(data?.data) && isRow(data.data.allowance) ? data.data.allowance : null;
  const projectRequired = ["overview", "logs", "destinations", "security", "billing"].includes(section ?? "");
  const scopes = isRow(catalog?.data) ? rows(catalog.data.scopes) : null;
  return <div className="hs-dashboard min-h-screen bg-[#09090b] text-zinc-100 flex flex-col lg:flex-row">
    <aside className="lg:w-64 shrink-0 bg-[#0c0c0e] border-b lg:border-b-0 lg:border-r border-zinc-800 p-4 space-y-4">
      <div className="font-semibold text-sm">Hookstride <span className="text-xs text-emerald-300 ml-2">Production</span></div>
      <Link href="/dashboard-test" className="block rounded-lg border border-zinc-700 p-2 text-xs text-amber-300">Switch to Testing preview</Link>
      <nav aria-label="Live dashboard" className="grid grid-cols-2 lg:grid-cols-1 gap-1">
        {nav.map(([id, title]) => <Link key={id} href={href(id)} aria-current={section === id ? "page" : undefined} prefetch={false} className={"rounded-lg p-2 text-xs " + (section === id ? "bg-indigo-600/15 text-indigo-200" : "text-zinc-300 hover:bg-zinc-800")}>{title}</Link>)}
        {pending.map(title => <span key={title} className="rounded-lg p-2 text-xs text-zinc-500" aria-disabled="true">{title} <small>(not connected)</small></span>)}
      </nav>
      {user && <p className="text-xs text-zinc-400 break-all">{str(user.email)}</p>}
    </aside>
    <main className="flex-1 min-w-0 p-4 sm:p-6 space-y-5">
      <header className="flex flex-wrap justify-between gap-3 items-start"><div><p className="text-xs text-emerald-300">Live · Production</p><h1 className="text-xl font-semibold">{nav.find(([id]) => id === section)?.[1]}</h1></div>
        <Link href={href(section ?? "overview")} prefetch={false} className="rounded-lg border border-zinc-700 px-3 py-2 text-xs">Refresh</Link>
      </header>
      {!ready ? <Notice>Workspace and project inventory could not be loaded or verified. No preview data is substituted.</Notice> : <>
        {projects.length > 0 && <section className={card} aria-label="Active project"><h2 className="text-xs text-zinc-400">Select project</h2><div className="flex flex-wrap gap-2">{projects.map(p => <Link key={str(p.id)} href={href(section ?? "overview", str(p.id))} prefetch={false} aria-current={p.id === projectId ? "true" : undefined} className={"rounded-lg border px-3 py-2 text-xs " + (p.id === projectId ? "border-indigo-400 text-indigo-200" : "border-zinc-700")}>{str(p.name)}</Link>)}</div></section>}
        {projectRequired && !selected ? <Notice>{projects.length ? "The selected project is unavailable." : "No Production projects found."} <Link className="underline" href={href("projects", null)}>View projects</Link></Notice> : null}
        {section === "projects" && <section className="space-y-4">{projects.length === 0 ? <p className={card}>No Production projects found.</p> : <div className="grid grid-cols-1 md:grid-cols-2 gap-4">{projects.map(p => <div key={str(p.id)} className={card}><h2 className="font-semibold">{str(p.name)}</h2><p className="text-xs text-zinc-400">{str(p.account_name)} · {str(p.role)}</p><p className="font-mono text-xs text-zinc-500">{str(p.id)}</p><Link className="text-sm text-indigo-300" href={href("overview", str(p.id))}>Open project →</Link></div>)}</div>}</section>}
        {section === "workspace" && <section className="grid gap-4 md:grid-cols-2">{memberships.map(m => <div className={card} key={str(m.account_id)}><h2 className="font-semibold">{str(m.account_name)}</h2><p className="text-xs">Your role: {str(m.role)}</p><p className="text-xs text-zinc-400">Project creation: {m.can_create_project === true ? "Allowed by backend" : m.can_create_project === false ? "Not allowed by backend" : "Unknown"}</p></div>)}{memberships.length === 0 && <p className={card}>No workspace memberships found.</p>}</section>}
        {section === "account" && <section className={card}><h2>Account profile</h2><p className="text-sm">{str(user.first_name)} {str(user.last_name)}</p><p className="text-sm break-all">{str(user.email)}</p></section>}
        {selected && section === "overview" && <section className="space-y-4">
          <h2 className="text-sm font-semibold">Last 24 hours</h2>
          {metrics ? <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4"><DataCard label="Events" value={count(metrics.events.total)}/><DataCard label="Delivered" value={count(metrics.events.delivered)}/><DataCard label="Failed" value={count(metrics.events.failed)}/><DataCard label="Pending" value={count(metrics.events.pending)}/></div> : <Notice>Delivery metrics unavailable.</Notice>}
          <h2 className="text-sm font-semibold">Workspace allowance</h2>
          {allowance ? <div className="grid gap-4 sm:grid-cols-2"><DataCard label="Plan" value={str(allowance.effective_plan)}/><DataCard label="Events remaining" value={count(allowance.events_remaining)}/></div> : <Notice>Usage unavailable.</Notice>}
        </section>}
        {selected && section === "billing" && (allowance ? <div className="grid gap-4 sm:grid-cols-2"><DataCard label="Plan" value={str(allowance.effective_plan)}/><DataCard label="Events remaining" value={count(allowance.events_remaining)}/><DataCard label="Flex credits remaining" value={count(allowance.flex_credits_remaining)}/><DataCard label="Event quota" value={count(allowance.event_quota)}/></div> : <Notice>Billing allowance unavailable.</Notice>)}
        {selected && (section === "logs" || section === "destinations" || section === "security") && <>
          {list === null ? <Notice>{section === "security" ? "API key inventory unavailable." : "Inventory unavailable."}</Notice> : list.length === 0 ? <p className={card}>No records found.</p> : <div className="grid gap-4 md:grid-cols-2">{list.map((item, i) => <article className={card} key={typeof item.id === "string" ? item.id : i}>
            <h2 className="font-medium text-sm">{str(section === "logs" ? item.event_type : item.name)}</h2>
            {section === "logs" ? <><p className="text-xs">{str(item.status)} · {str(item.destination_name)}</p><p className="text-xs text-zinc-400">{str(item.created_at)}</p></> : section === "destinations" ? <><p className="text-xs">{item.is_active === true ? "Active" : item.is_active === false ? "Paused" : "Unknown"}</p><p className="text-xs text-zinc-400 break-all">{str(item.url)}</p></> : <><p className="text-xs font-mono">{str(item.masked_key)}</p><p className="text-xs">{item.is_active === true ? "Active flag" : item.is_active === false ? "Inactive" : "Unknown"} · Expires: {str(item.expires_at)}</p><p className="text-xs text-zinc-400">{Array.isArray(item.scopes) ? item.scopes.filter(v => typeof v === "string").join(", ") : item.scopes === null ? "Standard project permissions" : "Permissions unavailable"}</p></>}
          </article>)}</div>}
          {section === "logs" && list !== null && <p className="text-xs text-zinc-400">Showing the first page of delivery history. Replay and filtering are not connected in this checkpoint.</p>}
          {section === "security" && <section className={card}><h2 className="font-semibold text-sm">Backend scope catalog</h2>{scopes === null ? <p className="text-xs text-zinc-400">Scope catalog unavailable.</p> : <><p className="text-xs text-zinc-400">Read-only catalog. Restricted key issuance is not connected.</p><ul className="space-y-2">{scopes.map((s, i) => <li key={typeof s.id === "string" ? s.id : i} className="text-xs"><code>{str(s.id)}</code> — {str(s.description)} <span className="text-zinc-400">({s.available === true ? "Available" : "Unavailable"})</span></li>)}</ul></>}</section>}
        </>}
      </>}
    </main>
  </div>;
}
