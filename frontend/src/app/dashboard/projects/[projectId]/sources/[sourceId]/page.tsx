import Link from "next/link";
import { notFound } from "next/navigation";

import { EntityDetailCard } from "@/components/dashboard-entity-detail";
import { InventoryUrlCopy } from "@/components/inventory-url-copy";
import styles from "@/components/connection-inventory.module.css";
import { connectionInventory, inventoryUuid, inventoryWebhookUrl } from "@/lib/connection-inventory";
import { readConnectionInventory, readRecentSourceDeliveries } from "@/lib/read-connection-inventory";

export const metadata = { title: "Source details" };

export default async function SourcePage({ params }: { params: Promise<{ projectId: string; sourceId: string }> }) {
  const { projectId, sourceId } = await params;
  if (!inventoryUuid.test(sourceId)) notFound();
  const config = await readConnectionInventory(projectId);
  const base = "/dashboard/projects/" + projectId;
  if (!config) return <section className="workspace-card" role="alert">
    <h1>Source could not be loaded</h1><Link href={base + "/sources"}>Back to sources</Link>
  </section>;
  const source = config.sources.find(item => item.id.toLowerCase() === sourceId.toLowerCase());
  if (!source) notFound();
  const url = inventoryWebhookUrl(source, process.env.NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN ?? "");
  const recent = await readRecentSourceDeliveries(projectId, source.id, config.token);
  const canManage = ["owner", "admin", "developer"].includes(config.project.role ?? "");
  const eventQuery = new URLSearchParams({ origin: "incoming", source_id: source.id });
  const destinations = connectionInventory([source], config.destinations, config.routes, config.bindings);
  return <div className="workspace-main space-y-4">
    <header className="space-y-3">
      <Link className="workspace-back" href={base + "/sources"}>← Sources</Link>
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="break-words text-base font-semibold">{source.name}</h1>
        <span className="workspace-badge">{source.is_active ? "Active" : "Paused"}</span>
        <span className="workspace-badge">Live Mode</span>
      </div>
    </header>
    <EntityDetailCard title="General settings">
      <p>{source.provider} · {source.routing === "reference" ? "Reference mapping" : source.routing === "rules" ? "Event rules" : "Routing unavailable"}</p>
      <label className="workspace-field">Source name
        <input value={source.name} readOnly disabled />
      </label>
      <div className="workspace-actions">
        <button type="button" className="workspace-button workspace-button-alt" disabled>Save changes</button>
        <button type="button" className="workspace-button workspace-button-alt" disabled>{source.is_active ? "Pause" : "Resume"}</button>
      </div>
      <p className="workspace-muted">Renaming and pausing sources are unavailable in Live Mode.</p>
    </EntityDetailCard>
    <EntityDetailCard title="Incoming webhook URL">
      <div className={styles.url}>
        {url ? <InventoryUrlCopy url={url} /> : <p>Incoming URL is unavailable for this source.</p>}
      </div>
    </EntityDetailCard>
    <EntityDetailCard title="Routing summary">
      {destinations.length > 0 ? <ul className={styles.list}>
        {destinations.map(row => <li className={styles.row} key={row.id}>
          <strong>{row.destination?.name ?? "Destination name unavailable"}</strong>
          <span>{row.status}</span>
          <span>{source.routing === "reference" ? row.bindingCount + " configured mappings" : row.routes.length + " configured rules"}</span>
        </li>)}
      </ul> : <p>No routes are configured for this source.</p>}
      {canManage ? <Link className="workspace-button workspace-button-alt" href={base + "/incoming"}>Manage source and routing</Link> :
        <button className="workspace-button workspace-button-alt" type="button" disabled>Manage source and routing</button>}
    </EntityDetailCard>
    <EntityDetailCard title="Recent deliveries">
      <p>Delivery results from this source. A request may produce more than one delivery.</p>
      {!recent ? <p role="status">Delivery data is unavailable right now.</p> :
        !recent.results.length ? <p>No deliveries recorded for this source.</p> :
          <ul className={styles.list}>
            {recent.results.slice(0, 5).map(event => <li className={styles.row} key={event.id}>
              <Link href={base + "/events/" + event.id}>{event.event_type || "Delivery details"}</Link>
              <span>{event.status}</span>
              <span>{event.destination_name}</span>
              <time dateTime={event.created_at}>{new Date(event.created_at).toLocaleString("en-GB", { timeZone: "UTC" })} UTC</time>
            </li>)}
          </ul>}
      <Link href={base + "/events?" + eventQuery.toString()}>Open delivery logs for this source</Link>
    </EntityDetailCard>
  </div>;
}
