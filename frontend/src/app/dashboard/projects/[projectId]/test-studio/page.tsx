import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { DashboardTestStudio } from "@/components/dashboard-test-studio";
import { djangoFetch } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { destinationPageNumber, parseDestinationPage } from "@/lib/destination-pages";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";

export const metadata = { title: "Test Webhook Studio" };

export default async function TestStudioPage({ params, searchParams }: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<{ page?: string | string[] }>;
}) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const base = "/dashboard/projects/" + projectId;
  const api = "/control/v2/projects/" + projectId + "/";
  const page = destinationPageNumber((await searchParams).page);
  const project = await boundedBackendRead(signal => djangoFetch(api, { signal }, token),
    async response => await response.json() as Project);
  if (project?.status === 401) redirect("/login");
  if (project?.status === 403 || project?.status === 404) notFound();
  if (!project?.data) return <p role="alert" className="error">Could not load this project.</p>;
  if (!project.data.is_active || !["owner", "admin", "developer"].includes(project.data.role ?? "")) notFound();
  const read = await boundedBackendRead(
    signal => djangoFetch(api + "destinations/?page=" + page, { signal }, token),
    async response => parseDestinationPage(await response.json(), page),
  );
  if (read?.status === 401) redirect("/login");
  if (read?.status === 404 && page > 1) redirect(base + "/test-studio");
  const result = read?.data;
  return (
    <div className="workspace-main">
      <header className="workspace-heading"><div>
        <Link className="workspace-back" href={base}>← Overview</Link>
        <p className="kicker">OBSERVABILITY &amp; DELIVERY</p>
        <h1>Interactive Test Webhook Studio</h1>
        <p>Send a signed test and inspect the delivery in this project.</p>
      </div></header>
      {result ? <>
        <DashboardTestStudio key={projectId + ":" + page} projectId={projectId} destinations={result.results.filter((item) => item.is_active)} />
        {(result.next || result.previous) && <nav className="workspace-actions" aria-label="Destination pages">
          {result.previous && <Link className="workspace-button workspace-button-alt" href={base + "/test-studio?page=" + (page - 1)}>Previous destinations</Link>}
          {result.next && <Link className="workspace-button workspace-button-alt" href={base + "/test-studio?page=" + (page + 1)}>Next destinations</Link>}
        </nav>}
      </> : <p role="alert" className="error">Could not load destinations. <Link href={base + "/destinations"}>Open destinations</Link>.</p>}
    </div>
  );
}
