import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { EntityDetailCard, LiveDestinationHeader } from "@/components/dashboard-entity-detail";
import { DestinationGeneralForm } from "@/components/destination-general-form";
import { djangoFetch } from "@/lib/backend";
import { inventoryUuid } from "@/lib/connection-inventory";
import { sessionToken } from "@/lib/session";
import type { Destination, Project } from "@/lib/types";

export const metadata = { title: "Destination details" };

export default async function DestinationPage({ params }: { params: Promise<{ projectId: string; destinationId: string }> }) {
  const { projectId, destinationId } = await params;
  if (!inventoryUuid.test(projectId) || !inventoryUuid.test(destinationId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const path = "/control/v2/projects/" + projectId + "/";
  const list = "/dashboard/projects/" + projectId + "/destinations";
  const [projectResult, destinationResult] = await Promise.all([
    djangoFetch(path, {}, token),
    djangoFetch(path + "destinations/" + destinationId + "/", {}, token),
  ]).catch(() => [null, null] as const);
  if (projectResult?.status === 401 || destinationResult?.status === 401) redirect("/login");
  if ([projectResult?.status, destinationResult?.status].some(status => status === 403 || status === 404)) notFound();
  const destination = destinationResult?.ok ? await destinationResult.json().catch(() => null) as Destination | null : null;
  const project = projectResult?.ok ? await projectResult.json().catch(() => null) as Project | null : null;
  if (!project || !destination || typeof destination.id !== "string" || destination.id.toLowerCase() !== destinationId.toLowerCase()) {
    return <p role="alert">Could not load this destination. <Link href={list}>Return to destinations</Link>.</p>;
  }
  const canManage = ["owner", "admin", "developer"].includes(project.role ?? "");
  return (
    <div className="workspace-main space-y-4">
      <LiveDestinationHeader projectId={projectId} destinationId={destinationId} title={destination.name} active="General">
        <p className="text-xs">{destination.is_active ? "Active" : "Paused"}</p>
      </LiveDestinationHeader>
      <EntityDetailCard title="General settings">
        <DestinationGeneralForm projectId={projectId} initial={destination} canManage={canManage} />
        <div className="border-t border-zinc-200 pt-3 [html[data-theme=dark]_&]:border-zinc-800">
          {canManage ? <Link className="workspace-button workspace-button-alt" href={list}>Manage pause, secret rotation, and deletion</Link> :
            <button className="workspace-button workspace-button-alt" disabled>Manage destination</button>}
        </div>
      </EntityDetailCard>
    </div>
  );
}
