import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { BillingManager } from "@/components/billing-manager";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { Project, Usage } from "@/lib/types";
import type { BillingResponse } from "@/lib/console-entities";

export const metadata = { title: "Billing" };

export default async function BillingPage({
  params,
  searchParams,
}: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<{ reference?: string; trxref?: string }>;
}) {
  const { projectId } = await params;
  const paramsQuery = await searchParams;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const [projectResponse, billingResponse, usage] = await Promise.all([
    djangoFetch("/control/v1/projects/" + projectId + "/", {}, token),
    djangoFetch("/control/v1/projects/" + projectId + "/billing/", {}, token),
    djangoFetch("/control/v1/projects/" + projectId + "/usage/", { signal: AbortSignal.timeout(3000) }, token)
      .then(async (response) => response.ok ? (await response.json() as Usage).allowance : undefined)
      .catch(() => undefined),
  ]);
  if (projectResponse.status === 401 || billingResponse.status === 401)
    redirect("/login");
  if (projectResponse.status === 404 || billingResponse.status === 404)
    notFound();
  if (!projectResponse.ok || !billingResponse.ok)
    return <p className="error">Billing unavailable.</p>;
  const [project, billing] = await Promise.all([
    projectResponse.json() as Promise<Project>,
    billingResponse.json() as Promise<BillingResponse>,
  ]);
  if (project.role !== "owner")
    return <p className="error">Only owners can manage billing.</p>;
  const reference = (paramsQuery.reference || paramsQuery.trxref || "").slice(
    0,
    100,
  );
  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <Link
            className="workspace-back"
            href={"/dashboard/projects/" + projectId}
          >
            ← Overview
          </Link>
          <p className="kicker">PROJECT BILLING</p>
          <h1>Billing for {project.name}</h1>
          <p>
            <strong>
              {project.account_name} / {project.name}
            </strong>
          </p>
        </div>
        <span className="workspace-badge">{billing.subscription.status}</span>
      </header>
      <BillingManager
        projectId={projectId}
        initial={billing}
        allowance={usage}
        reference={reference}
        projectLabel={project.account_name + " / " + project.name}
      />
    </div>
  );
}
