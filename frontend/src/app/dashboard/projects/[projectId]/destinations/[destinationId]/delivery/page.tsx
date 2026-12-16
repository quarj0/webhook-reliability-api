import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { EntityDetailCard, LiveDestinationHeader } from "@/components/dashboard-entity-detail";
import { LiveRecoveryUnavailable } from "@/components/dashboard-recovery-policy";
import { ProjectRecoverySettings } from "@/components/project-recovery-settings";
import { readProjectRecovery } from "@/lib/project-recovery-read";
import { DeliveryContractForm } from "@/components/delivery-contract-form";
import { parseDeliveryContract } from "@/lib/delivery-contract";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { Destination, Project } from "@/lib/types";

export const metadata = { title: "Delivery settings" };

export default async function DeliverySettingsPage({
  params,
}: {
  params: Promise<{ projectId: string; destinationId: string }>;
}) {
  const { projectId, destinationId } = await params;
  if (![projectId, destinationId].every((id) => /^[a-f0-9-]{36}$/i.test(id)))
    notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const base = "/control/v2/projects/" + projectId + "/";
  const destinationPath = base + "destinations/" + destinationId + "/";
  const [projectResponse, destinationResponse, settingsResponse] = await Promise.all([
    djangoFetch(base, {}, token).catch(() => null),
    djangoFetch(destinationPath, {}, token).catch(() => null),
    djangoFetch(destinationPath + "delivery/", {}, token).catch(() => null),
  ]);
  if ([projectResponse, destinationResponse, settingsResponse].some(result => result?.status === 401)) redirect("/login");
  if ([projectResponse, destinationResponse].some(result => result?.status === 404 || result?.status === 403)) notFound();
  if (!projectResponse?.ok || !destinationResponse?.ok) return <p role="alert">Could not load this destination.</p>;
  const project = (await projectResponse.json()) as Project;
  const destination = await destinationResponse.json().catch(() => null) as Destination | null;
  const title = destination?.name || "Delivery settings";
  if (!["owner", "admin", "developer"].includes(project.role ?? "") || !settingsResponse?.ok) {
    const readOnly = !["owner", "admin", "developer"].includes(project.role ?? "") || settingsResponse?.status === 403;
    return (
      <div className="workspace-main space-y-4">
        <LiveDestinationHeader projectId={projectId} destinationId={destinationId} title={title} active="Delivery" />
        <EntityDetailCard title="Delivery format & authentication">
          <p role="status">{readOnly ? "You may not change delivery contracts." : "Destination settings are unavailable right now."}</p>
          <button type="button" className="workspace-button" disabled>Save delivery settings</button>
        </EntityDetailCard>
      </div>
    );
  }
  const recovery = await readProjectRecovery(projectId, token);
  const contract = parseDeliveryContract(await settingsResponse.json().catch(() => null), destinationId);
  if (!contract) return <div className="workspace-main space-y-4"><LiveDestinationHeader projectId={projectId} destinationId={destinationId} title={title} active="Delivery" /><p role="alert">Destination settings could not be confirmed.</p></div>;
  return (
    <div className="workspace-main space-y-4">
      <LiveDestinationHeader projectId={projectId} destinationId={destinationId} title={title} active="Delivery">
        <p className="text-xs">Choose how Hookstride signs and formats events sent to a receiver in {project.name}.</p>
      </LiveDestinationHeader>
      <p className="muted mb-4 text-sm">
        <Link className="underline underline-offset-4" href="/docs#webhook-security">
          Signing and retries
        </Link>
        {" · "}
        <Link className="underline underline-offset-4" href="/docs#delivery-recovery">
          Recovery and diagnostics
        </Link>
      </p>
      <DeliveryContractForm
        initial={contract}
        projectId={projectId}
        destinationId={destinationId}
        transformationsAvailable={project.workspace_plan_features?.included.payload_transformations !== false}
      />
      <EntityDetailCard title="Automatic replay">{recovery ? <ProjectRecoverySettings projectId={projectId} destinationId={destinationId} initial={recovery} canManage /> : <LiveRecoveryUnavailable />}</EntityDetailCard>
    </div>
  );
}
