import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { DeliveryContractForm } from "@/components/delivery-contract-form";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";

export default async function DeliverySettingsPage({ params }: {
  params: Promise<{ projectId: string; destinationId: string }>;
}) {
  const { projectId, destinationId } = await params;
  if (![projectId,destinationId].every(id=>/^[a-f0-9-]{36}$/i.test(id))) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const base = "/control/v1/projects/" + projectId + "/";
  const [projectResponse, settingsResponse] = await Promise.all([
    djangoFetch(base, {}, token),
    djangoFetch(base+"destinations/"+destinationId+"/delivery/", {}, token),
  ]);
  if (projectResponse.status===401||settingsResponse.status===401) redirect("/login");
  if (projectResponse.status===404||settingsResponse.status===404) notFound();
  if (!projectResponse.ok||!settingsResponse.ok) {
    return <p role="alert" className="error">Destination settings unavailable.</p>;
  }
  const project = await projectResponse.json() as Project;
  if (!["owner","admin","developer"].includes(project.role??"")) {
    return <p role="alert" className="error">You may not change delivery contracts.</p>;
  }
  const contract = await settingsResponse.json() as {
    payload_format: string; field_map: Record<string,unknown>;
    auth_mode: string; credential_configured: boolean;
  };
  return <main><Link className="muted text-sm" href={"/dashboard/projects/"+projectId+"/destinations"}>
    ← Destinations</Link><h1 className="mt-8 text-3xl font-bold">Delivery contract</h1>
    <p className="muted mt-3">Choose how Hookstride signs and formats events sent to this receiver.</p>
    <DeliveryContractForm initial={contract} projectId={projectId} destinationId={destinationId}/>
  </main>;
}
