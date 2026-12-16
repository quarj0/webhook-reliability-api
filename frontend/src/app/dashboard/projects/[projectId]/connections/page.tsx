import Link from "next/link";

import styles from "@/components/connection-inventory.module.css";
import { LiveRoutingPreview } from "@/components/dashboard-routing-preview";
import { connectionInventory } from "@/lib/connection-inventory";
import { readConnectionInventory } from "@/lib/read-connection-inventory";

export const metadata = { title: "Connections" };

export default async function ConnectionsPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  const config = await readConnectionInventory(projectId);
  const base = "/dashboard/projects/" + projectId;
  const rows = config && connectionInventory(config.sources, config.destinations, config.routes, config.bindings);
  const canManage = config && ["owner", "admin", "developer"].includes(config.project.role ?? "");
  return <div className="workspace-main">
    <header className="workspace-heading">
      <div><p className="kicker">Configure</p><h1>Connections</h1>
        <p>See how incoming sources route to destinations.</p></div>
      {canManage && <Link className="workspace-button" href={base + "/connections/new"}>New connection</Link>}
    </header>
    {!rows ? <section className="workspace-card" role="alert">
      <h2>Connections could not be loaded</h2><Link href={base + "/connections"}>Try again</Link>
    </section> : !rows.length ? <section className="workspace-card">
      <h2>No connections yet</h2><p>Connect an incoming source to a destination to start routing verified events.</p>
      {canManage && <Link href={base + "/connections/new"}>Create your first connection</Link>}
    </section> : <section className="workspace-card" aria-label="Source to destination routes">
      <ul className={styles.list}>
        {rows.map(row => <li className={styles.row} key={row.id}>
          <div><small>Source · {row.source.provider}</small><Link href={base + "/sources/" + row.source.id}>{row.source.name}</Link></div>
          <span className={styles.arrow} aria-hidden="true">→</span>
          <div><small>Destination</small><strong>{row.destination?.name ?? "Destination details unavailable"}</strong>
            {!row.destination && <small>{row.destinationId}</small>}</div>
          <div><span className="workspace-badge">{row.statusReasons.length ? row.statusReasons.join(" · ") : row.status}</span>{row.statusReasons.length > 0 && <small>{row.status === "Paused" ? "Delivery is blocked by the indicated resource." : "Check the destination before relying on this connection."}</small>}</div>
          <div className={styles.rule}>
            {row.bindingCount > 0 ? <small>{row.bindingCount} reference {row.bindingCount === 1 ? "mapping" : "mappings"}</small> :
              row.routes.map(route => <small key={route.id}>{route.event_pattern && route.event_pattern !== "*" ? route.event_pattern : "Any event type"}
                {route.match_path || route.conditions ? " · Payload conditions" : ""}
                {!route.is_active ? " · Paused" : ""}</small>)}
          </div>
        </li>)}
      </ul>
      {canManage && <Link href={base + "/incoming"}>Manage sources and routing rules</Link>}
    </section>}
    {config && <LiveRoutingPreview />}
  </div>;
}
