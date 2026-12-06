import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { headers } from "next/headers";

import { BillingManager } from "@/components/billing-manager";
import { djangoFetch } from "@/lib/backend";
import { formatMoney } from "@/lib/display-currency";
import { visibleStagingBillingPreview } from "@/lib/staging-billing-preview";
import { PLAN_COMPARISON_HREF } from "@/lib/standard-billing-offers";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";
import { loadBillingAllowance } from "@/lib/workspace-allowance";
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
  const [projectResponse, billingResponse] = await Promise.all([
    djangoFetch("/control/v1/projects/" + projectId + "/", {}, token),
    djangoFetch("/control/v1/projects/" + projectId + "/billing/", {}, token),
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
  const { staging_catalog_preview: rawPreview, ...activeBilling } = billing;
  const preview = visibleStagingBillingPreview(
    rawPreview,
    (await headers()).get("host"),
    process.env.HOOKSTRIDE_BACKEND_ORIGIN,
  );
  const usage = await loadBillingAllowance(activeBilling, signal =>
    djangoFetch("/control/v1/projects/" + projectId + "/usage/", { signal }, token),
  );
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
        <span className="workspace-badge">{activeBilling.subscription.status}</span>
      </header>
      {preview && (
        <section className="workspace-card billing-staging-preview" aria-labelledby="staging-billing-preview">
          <div className="workspace-card-head">
            <div>
              <h2 id="staging-billing-preview">Revised billing preview</h2>
              <p>Dev preview only. These offers are not available at checkout.</p>
            </div>
          </div>
          <dl className="billing-staging-offers">
            <div>
              <dt>Free</dt>
              <dd>{preview.freeUnits.toLocaleString("en-GB")} event units per calendar month</dd>
            </div>
            <div>
              <dt>Team</dt>
              <dd>{formatMoney("GHS", preview.teamMinor / 100)} for {preview.teamUnits.toLocaleString("en-GB")} event units per 30 days</dd>
            </div>
            <div>
              <dt>Flex</dt>
              <dd>{formatMoney("GHS", preview.flexMinor / 100)} for {preview.flexCredits.toLocaleString("en-GB")} prepaid credits</dd>
            </div>
          </dl>
          <p className="workspace-muted">
            Checkout still uses the active offers below. Existing purchases are unchanged.
          </p>
          <p className="workspace-muted">
            <Link href={PLAN_COMPARISON_HREF} className="underline">View plan benefits and limits</Link>
            {" · "}
            <Link href="/billing-policy" className="underline">Read the Billing and Refund Policy</Link>
          </p>
        </section>
      )}
      <BillingManager
        projectId={projectId}
        initial={activeBilling}
        allowance={usage}
        reference={reference}
        projectLabel={project.account_name + " / " + project.name}
      />
    </div>
  );
}
