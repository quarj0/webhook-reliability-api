import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { readProjectRecovery } from "@/lib/project-recovery-read";
import { destinationReachabilityCapabilities } from "@/lib/destination-reachability";
import { DestinationManager } from "@/components/destination-manager";
import { djangoFetch } from "@/lib/backend";
import { destinationPageNumber, parseDestinationPage, parseDestinationCapacity, type DestinationCapacity } from "@/lib/destination-pages";
import { docsApiBaseUrl } from "@/lib/docs-api-base";
import { sessionToken } from "@/lib/session";
import type { Destination, PageResult, Project } from "@/lib/types";

export const metadata = { title: "Destinations" };

export default async function DestinationsPage({
  params,
  searchParams,
}: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<{ page?: string | string[] }>;
}) {
  const { projectId } = await params;
  const page = destinationPageNumber((await searchParams).page);
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const apiOrigin = docsApiBaseUrl().catch(() => null);
  let project: Project;
  let destinations: PageResult<Destination>;
  let capacity: DestinationCapacity | null = null;
  const recovery = readProjectRecovery(projectId, token);
  const root = "/dashboard/projects/" + projectId + "/destinations";
  try {
    const [projectResponse, listResponse] = await Promise.all([
      djangoFetch("/control/v2/projects/" + projectId + "/", {}, token),
      djangoFetch(
        "/control/v2/projects/" + projectId + "/destinations/?page=" + page,
        { signal: AbortSignal.timeout(5000) },
        token,
      ),
    ]);
    if (projectResponse.status === 404) notFound();
    if (projectResponse.status === 401 || listResponse.status === 401)
      redirect("/login");
    if (projectResponse.ok && listResponse.status === 404 && page > 1) redirect(root);
    if (!projectResponse.ok || !listResponse.ok)
      throw new Error("Request failed");
    const [projectData, listData] = await Promise.all([
      projectResponse.json(),
      listResponse.json(),
    ]);
    project = projectData;
    const parsed = parseDestinationPage(listData, page);
    if (!parsed) throw new Error("Invalid destination page");
    destinations = parsed;
    capacity = parseDestinationCapacity(listResponse.headers);
  } catch (error) {
    if (error && typeof error === "object" && "digest" in error) throw error;
    return (
      <p role="alert" className="error">
        Could not load destinations. <Link href={root}>Return to destinations</Link>.
      </p>
    );
  }
  const canManage = ["developer", "admin", "owner"].includes(
    project.role ?? "",
  );
  const reachability = destinationReachabilityCapabilities(project);
  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <Link
            href={"/dashboard/projects/" + projectId}
            className="workspace-back"
          >
            ← Overview
          </Link>
          <p className="kicker">PROJECT DESTINATIONS</p>
          <h1>Webhook destinations</h1>
        </div>
      </header>
      <DestinationManager
        key={projectId + ":" + page}
        projectId={projectId}
        pagination={{ page, count: destinations.count }}
        initial={destinations.results}
        initialCapacity={capacity}
        canManage={canManage}
        reachabilityAvailable={reachability.available}
        reachabilityRequired={reachability.required}
        atomicContractAvailable={project.atomic_destination_contract === true}
        transformationsAvailable={project.workspace_plan_features?.included.payload_transformations !== false}
        recoveryHealthAvailable={Boolean(project.event_api_origin)}
        recovery={await recovery}
        apiOrigin={project.event_api_origin || (await apiOrigin)}
      />
    </div>
  );
}
