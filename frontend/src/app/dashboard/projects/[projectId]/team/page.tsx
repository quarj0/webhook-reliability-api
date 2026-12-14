import { notFound, redirect } from "next/navigation";

import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";

export const metadata = { title: "Team" };

export default async function TeamPage({
  params,
}: {
  params: Promise<{ projectId: string }>;
}) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const response = await djangoFetch(
    "/control/v1/projects/" + projectId + "/",
    {},
    token,
  );
  if (response.status === 401) redirect("/login");
  if (response.status === 404) notFound();
  if (!response.ok)
    return (
      <p role="alert" className="error">
        Workspace unavailable.
      </p>
    );
  const project = (await response.json()) as Project;
  if (!["owner", "admin"].includes(project.role ?? "")) {
    return (
      <p role="alert" className="error">
        Only workspace owners and admins can manage members.
      </p>
    );
  }
  redirect("/dashboard/workspaces/" + project.account_id + "/settings?tab=team&project=" + projectId);
}
