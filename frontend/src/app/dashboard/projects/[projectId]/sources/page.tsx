import Link from "next/link";

import styles from "@/components/connection-inventory.module.css";
import { connectionInventory } from "@/lib/connection-inventory";
import { readConnectionInventory } from "@/lib/read-connection-inventory";

export const metadata = { title: "Sources" };

export default async function SourcesPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  const config = await readConnectionInventory(projectId);
  const base = "/dashboard/projects/" + projectId;
  const rows = config && connectionInventory(config.sources, config.destinations, config.routes, config.bindings);
  const counts = new Map<string, number>();
  for (const row of rows ?? []) counts.set(row.source.id, (counts.get(row.source.id) ?? 0) + 1);
  const canManage = config && ["owner", "admin", "developer"].includes(config.project.role ?? "");
  return <div className="workspace-main">
    <header className="workspace-heading">
      <div><p className="kicker">Configure</p><h1>Sources</h1>
        <p>Providers and services that send incoming webhooks.</p></div>
      {canManage && <Link className="workspace-button" href={base + "/incoming"}>Manage sources</Link>}
    </header>
    {!config ? <section className="workspace-card" role="alert">
      <h2>Sources could not be loaded</h2><Link href={base + "/sources"}>Try again</Link>
    </section> : !config.sources.length ? <section className="workspace-card">
      <h2>No sources yet</h2><p>A source gives your provider or service a webhook URL.</p>
      {canManage && <Link href={base + "/connections/new"}>Set up your first source</Link>}
    </section> : <section className="workspace-card" aria-label="Incoming webhook sources">
      <ul className={styles.list}>
        {config.sources.map(source => <li className={styles.row} key={source.id}>
          <div><small>{source.provider}</small><Link href={base + "/sources/" + source.id}>{source.name}</Link></div>
          <div><small>Routing</small>{source.routing === "reference" ? "Reference mapping" : source.routing === "rules" ? "Event rules" : "Unavailable"}</div>
          <div><small>Configured connections</small>{counts.get(source.id) ?? 0}</div>
          <span className="workspace-badge">{source.is_active ? "Active" : "Inactive"}</span>
        </li>)}
      </ul>
    </section>}
  </div>;
}
