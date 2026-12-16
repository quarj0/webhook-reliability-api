import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { LiveRecoveryUnavailable } from "@/components/dashboard-recovery-policy";
import { ProjectRecoverySettings } from "@/components/project-recovery-settings";
import { readProjectRecovery } from "@/lib/project-recovery-read";
import { DeliveryContractForm } from "@/components/delivery-contract-form";
import { parseDeliveryContract } from "@/lib/delivery-contract";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";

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
  const [projectResponse, settingsResponse] = await Promise.all([
    djangoFetch(base, {}, token),
    djangoFetch(
      base + "destinations/" + destinationId + "/delivery/",
      {},
      token,
    ),
  ]);
  if (projectResponse.status === 401 || settingsResponse.status === 401)
    redirect("/login");
  if (projectResponse.status === 404 || settingsResponse.status === 404)
    notFound();
  if (!projectResponse.ok || !settingsResponse.ok) {
    return (
      <p role="alert" className="error">
        Destination settings unavailable.
      </p>
    );
  }
  const project = (await projectResponse.json()) as Project;
  if (!["owner", "admin", "developer"].includes(project.role ?? "")) {
    return (
      <p role="alert" className="error">
        You may not change delivery contracts.
      </p>
    );
  }
  const recovery = await readProjectRecovery(projectId, token);
  const contract = parseDeliveryContract(await settingsResponse.json().catch(() => null), destinationId);
  if (!contract) return <p role="alert" className="error">Destination settings could not be confirmed.</p>;
  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <Link
            className="workspace-back"
            href={"/dashboard/projects/" + projectId + "/destinations"}
          >
            ← Destinations
          </Link>
          <p className="kicker">DESTINATION SETTINGS</p>
          <h1>Delivery settings</h1>
          <p>
            Choose how Hookstride signs and formats events sent to a receiver in{" "}
            {project.name}.
          </p>
        </div>
        <span className="workspace-badge">Secure receiver</span>
      </header>
      <p className="muted mb-4 text-sm">
        <Link className="underline underline-offset-4" href="/docs#webhook-security">
          Signing and retries
        </Link>
        {" · "}
        <Link className="underline underline-offset-4" href="/docs#delivery-recovery">
          Recovery and diagnostics
        </Link>
      </p>
      {recovery ? <section className="workspace-card"><h2>Automatic replay</h2><ProjectRecoverySettings projectId={projectId} destinationId={destinationId} initial={recovery} canManage={true}/></section> : <section className="workspace-card"><h2>Automatic replay</h2><LiveRecoveryUnavailable /></section>}
      <DeliveryContractForm
        initial={contract}
        projectId={projectId}
        destinationId={destinationId}
        transformationsAvailable={project.workspace_plan_features?.included.payload_transformations !== false}
      />
    </div>
  );
}
