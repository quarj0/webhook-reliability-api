import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { ArrowLeft } from "lucide-react";

import { DestinationManager } from "@/components/destination-manager";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { Destination, PageResult, Project } from "@/lib/types";

export default async function DestinationsPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  let project: Project;
  let destinations: PageResult<Destination>;
  try {
    const [projectResponse, listResponse] = await Promise.all([
      djangoFetch("/control/v1/projects/" + projectId + "/", {}, token),
      djangoFetch("/control/v1/projects/" + projectId + "/destinations/", {}, token),
    ]);
    if (projectResponse.status === 404 || listResponse.status === 404) notFound();
    if (projectResponse.status === 401 || listResponse.status === 401) redirect("/login");
    if (!projectResponse.ok || !listResponse.ok) throw new Error("Request failed");
    [project, destinations] = await Promise.all([projectResponse.json(), listResponse.json()]);
  } catch (error) {
    if (error && typeof error === "object" && "digest" in error) throw error;
    return <p role="alert" className="error">Could not load destinations.</p>;
  }
  const canManage = ["developer", "admin", "owner"].includes(project.role ?? "");
  return <main>
    <Link href={"/dashboard/projects/" + projectId} className="muted inline-flex items-center gap-2 text-sm"><ArrowLeft size={16}/> {project.name}</Link>
    <h1 className="mt-7 mb-3 text-3xl font-bold">Destinations</h1>
    <p className="muted mb-8">Configure the receiving endpoints for this project. Each destination has its own signing secret.</p>
    <DestinationManager projectId={projectId} initial={destinations.results} canManage={canManage}/>
    {destinations.next && <p className="muted mt-4 text-sm">Showing the first 50 destinations. Additional pages will be available in the completed dashboard.</p>}
  </main>;
}
