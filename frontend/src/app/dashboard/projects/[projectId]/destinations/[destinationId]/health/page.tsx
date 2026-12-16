import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { LiveDestinationHeader } from "@/components/dashboard-entity-detail";
import { DestinationRecoveryHealth, parseRecoverySnapshot, type RecoverySnapshot } from "@/components/destination-recovery-health";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const metadata = { title: "Destination recovery" };

export default async function DestinationHealthPage({
  params,
}: {
  params: Promise<{ projectId: string; destinationId: string }>;
}) {
  const { projectId, destinationId } = await params;
  const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
  if (!uuid.test(projectId) || !uuid.test(destinationId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const base = "/control/v2/projects/" + projectId + "/destinations/" + destinationId + "/";
  let name = "Destination recovery";
  let snapshot: RecoverySnapshot | null = null;
  try {
    // Confirm the destination independently so a missing health endpoint on
    // an older backend cannot be mistaken for a missing or foreign destination.
    const destination = await djangoFetch(base, {}, token);
    if (destination.status === 401) redirect("/login");
    if (destination.status === 404 || destination.status === 403) notFound();
    if (destination.ok) {
      const data = await destination.json().catch(() => null);
      if (typeof data?.name === "string") name = data.name;
      const response = await djangoFetch(base + "health/", {}, token);
      if (response.status === 401) redirect("/login");
      if (response.ok) {
        snapshot = parseRecoverySnapshot(await response.json(), projectId, destinationId);
      }
    }
  } catch (error) {
    if (error && typeof error === "object" && "digest" in error) throw error;
  }
  return (
    <div className="workspace-main space-y-4">
      <LiveDestinationHeader projectId={projectId} destinationId={destinationId} title={name} active="Health">
        <p className="text-xs">Inspect outstanding work, receiver backpressure and recovery state.</p>
      </LiveDestinationHeader>
      <DestinationRecoveryHealth snapshot={snapshot} />
      <p className="workspace-muted">
        <Link className="underline underline-offset-4" href="/docs#delivery-recovery">Recovery and diagnostics guide</Link>
      </p>
    </div>
  );
}
