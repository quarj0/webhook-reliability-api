import Link from "next/link";
import { destinationReachabilityCapabilities } from "@/lib/destination-reachability";
import { notFound, redirect } from "next/navigation";

import { DestinationManager } from "@/components/destination-manager";
import { djangoFetch } from "@/lib/backend";
import { docsApiBaseUrl } from "@/lib/docs-api-base";
import { sessionToken } from "@/lib/session";
import type { Destination, PageResult, Project } from "@/lib/types";

export const metadata = { title: "Destinations" };

export default async function DestinationsPage({
  params,
}: {
  params: Promise<{ projectId: string }>;
}) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const apiOrigin = docsApiBaseUrl().catch(() => null);
  let project: Project;
  let destinations: PageResult<Destination>;
  try {
    const [projectResponse, listResponse] = await Promise.all([
      djangoFetch("/control/v1/projects/" + projectId + "/", {}, token),
      djangoFetch(
        "/control/v1/projects/" + projectId + "/destinations/",
        {},
        token,
      ),
    ]);
    if (projectResponse.status === 404 || listResponse.status === 404)
      notFound();
    if (projectResponse.status === 401 || listResponse.status === 401)
      redirect("/login");
    if (!projectResponse.ok || !listResponse.ok)
      throw new Error("Request failed");
    [project, destinations] = await Promise.all([
      projectResponse.json(),
      listResponse.json(),
    ]);
  } catch (error) {
    if (error && typeof error === "object" && "digest" in error) throw error;
    return (
      <p role="alert" className="error">
        Could not load destinations.
      </p>
    );
  }
  const canManage = ["developer", "admin", "owner"].includes(
    project.role ?? "",
  );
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
        projectId={projectId}
        initial={destinations.results}
        canManage={canManage}
        {...destinationReachabilityCapabilities(project)}
        apiOrigin={project.event_api_origin || (await apiOrigin)}
      />
      {destinations.next && (
        <p className="muted mt-4 text-sm">
          Showing the first 50 destinations. Additional results are not
          displayed on this page.
        </p>
      )}
    </div>
  );
}
