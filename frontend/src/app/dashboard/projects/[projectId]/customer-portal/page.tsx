import Link from "next/link";
import { CustomerPortalUnavailable } from "@/components/dashboard-reference-states";
import { notFound, redirect } from "next/navigation";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const metadata = { title: "Customer Portal" };

export default async function CustomerPortalPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const read = await boundedBackendRead(signal => djangoFetch("/control/v2/projects/" + projectId + "/", { signal }, token), async () => true);
  if (read?.status === 401) redirect("/login");
  if (read?.status === 403 || read?.status === 404) notFound();
  if (!read?.ok) return <p className="error" role="alert">Could not load this project.</p>;
  return (
    <div className="workspace-main">
      <CustomerPortalUnavailable />
      <p className="text-center">
        <Link className="workspace-button workspace-button-alt" href={"/dashboard/projects/" + projectId + "/destinations"}>Manage project destinations</Link>
      </p>
    </div>
  );
}
