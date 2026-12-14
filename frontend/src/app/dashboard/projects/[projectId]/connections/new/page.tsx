import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { ConnectionWizard } from "@/components/connection-wizard";
import { djangoFetch } from "@/lib/backend";
import { parseDestinationPage } from "@/lib/destination-pages";
import { destinationReachabilityCapabilities } from "@/lib/destination-reachability";
import { readIngressCapacity } from "@/lib/ingress-capacity";
import { safeIngestOrigin } from "@/lib/connection-wizard-contract";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";

export const metadata = { title: "New connection" };

export default async function NewConnectionPage({ params }: {
  params: Promise<{ projectId: string }>;
}) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const projectRoot = "/dashboard/projects/" + projectId;
  const root = "/control/v1/projects/" + projectId + "/";
  const configuration = await Promise.all(
    ["", "destinations/", "incoming/sources/", "incoming/routes/"].map((path) =>
      djangoFetch(root + path, { signal: AbortSignal.timeout(5500) }, token)
        .catch(() => null),
    ),
  );
  if (configuration[0]?.status === 404) notFound();
  if (configuration.some((response) => response?.status === 401)) redirect("/login");

  const [project, listing, sourceList, routes] = await Promise.all(
    configuration.map((response) => response?.ok ? response.json().catch(() => null) : null),
  );
  const destinations = parseDestinationPage(listing, 1);
  const capabilitiesKnown = Array.isArray(sourceList?.sources) && Array.isArray(routes?.routes);
  const canCreate = project?.is_active === true && ["owner", "admin", "developer"].includes(project.role ?? "");
  const available = destinations && capabilitiesKnown && project;
  const reachability = available ? destinationReachabilityCapabilities(project as Project) : null;

  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <Link className="workspace-back" href={projectRoot + "/connections"}>← Connections</Link>
          <p className="kicker">INCOMING CONNECTIONS</p>
          <h1>Create a connection</h1>
          <p>Pick a sender, choose where verified events go, then confirm a delivery.</p>
        </div>
      </header>
      {!available ? (
        <section className="workspace-card">
          <p role="alert">Could not load incoming connection settings. No changes were made.</p>
          <Link href={projectRoot + "/incoming"} className="workspace-back">Open incoming settings</Link>
        </section>
      ) : !canCreate ? (
        <p className="workspace-empty">Only owners, admins and developers can create connections in an active project.</p>
      ) : (
        <ConnectionWizard
          key={projectId}
          projectId={projectId}
          destinations={destinations}
          shopifyAvailable={Boolean(safeIngestOrigin(sourceList.shopify_ingest_origin))}
          goCustom={sourceList.go_custom_enabled === true}
          sourceCapacity={readIngressCapacity(sourceList)}
          routeCapacity={readIngressCapacity(routes)}
          legacyIngestOrigin={safeIngestOrigin(process.env.NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN, true)}
          reachabilityAvailable={reachability?.available}
          reachabilityRequired={reachability?.required}
          atomicContractAvailable={project.atomic_destination_contract === true}
          transformationsAvailable={project.workspace_plan_features?.included.payload_transformations !== false}
        />
      )}
    </div>
  );
}
