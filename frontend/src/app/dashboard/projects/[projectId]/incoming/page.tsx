import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { IncomingManager } from "@/components/incoming-manager";
import { LocalPreviewGuide } from "@/components/local-preview-guide";
import { checkLocalPreview } from "@/lib/local-preview";
import { parseDestinationPage } from "@/lib/destination-pages";
import { readIngressCapacity } from "@/lib/ingress-capacity";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { Destination, PageResult, Project } from "@/lib/types";
import type {
  IncomingBinding,
  IncomingRegistrationKey,
  IncomingRoute,
  IncomingSource,
} from "@/lib/console-entities";

export const metadata = { title: "Incoming webhooks" };

export default async function IncomingPage({
  params,
}: {
  params: Promise<{ projectId: string }>;
}) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const base = "/control/v1/projects/" + projectId + "/";
  const responses = await Promise.all([
    djangoFetch(base, {}, token),
    djangoFetch(base + "destinations/", {}, token),
    djangoFetch(base + "incoming/sources/", {}, token),
    djangoFetch(base + "incoming/routes/", {}, token),
    djangoFetch(base + "incoming/bindings/", {}, token),
    djangoFetch(base + "incoming/registration-keys/", {}, token),
  ]);
  if (responses.some((r) => r.status === 401)) redirect("/login");
  if (responses[0].status === 404) notFound();
  const gatewayUnavailable =
    responses[0].ok &&
    responses[1].ok &&
    responses.slice(2).every((response) => response.status === 404);
  if (responses.some((r) => !r.ok))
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
            <p className="kicker">INCOMING CONNECTIONS</p>
            <h1>
              {gatewayUnavailable
                ? "Incoming webhooks are unavailable"
                : "Could not load incoming connections"}
            </h1>
            <p>
              {gatewayUnavailable
                ? "Incoming connections are not available right now. Your existing outgoing destinations and deliveries are unaffected."
                : "We couldn’t load your incoming connections. Try again or contact support if the problem continues."}
            </p>
          </div>
        </header>
        <section className="workspace-card">
          <h2>
            {gatewayUnavailable
              ? "Outgoing webhooks are still available"
              : "Try again"}
          </h2>
          <p>
            {gatewayUnavailable
              ? "You can continue managing destinations while incoming connections are unavailable."
              : "If the problem continues, contact support with the time of the error. Never include API tokens or signing secrets."}
          </p>
          <Link
            className="workspace-button"
            href={"/dashboard/projects/" + projectId + "/incoming"}
          >
            Retry connections →
          </Link>{" "}
          <Link
            className="workspace-button workspace-button-alt"
            href={"/dashboard/projects/" + projectId + "/destinations"}
          >
            Manage destinations →
          </Link>
        </section>
      </div>
    );
  const [project, destinations, sources, routes, bindings, registration] =
    await Promise.all([
      responses[0].json() as Promise<Project>,
      responses[1].json() as Promise<PageResult<Destination>>,
      responses[2].json() as Promise<{
        sources: IncomingSource[];
        shopify_ingest_origin?: string;
        go_custom_enabled?: boolean;
      }>,
      responses[3].json() as Promise<{ routes: IncomingRoute[] }>,
      responses[4].json() as Promise<{ bindings: IncomingBinding[] }>,
      responses[5].json() as Promise<{ keys: IncomingRegistrationKey[] }>,
    ]);
  const destinationPage = parseDestinationPage(destinations, 1);
  if (!destinationPage) return <p role="alert" className="error">Could not load the destination list. Refresh incoming connections.</p>;
  const canManage = ["owner", "admin", "developer"].includes(project.role ?? "");
  // Do not infer feature availability from a provider or a merged PR.
  // The authenticated control API and explicit dev origin must both agree.
  const localPreview = canManage && await checkLocalPreview(
    process.env.HOOKSTRIDE_PUBLIC_API_ORIGIN?.trim() ?? "",
    signal => djangoFetch(base + "local-sessions/", { signal }, token),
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
          <p className="kicker">INBOUND CONNECTIONS</p>
          <h1>Incoming webhooks</h1>
          <p>
            Connect providers and route verified incoming events only to
            destinations in {project.name}.
          </p>
        </div>
        <span className="workspace-badge">
          {sources.sources.length} sources
        </span>
      </header>
      <IncomingManager
        projectId={projectId}
        canManage={canManage}
        destinationPage={destinationPage}
        initialSources={sources.sources}
        initialSourceCapacity={readIngressCapacity(sources)}
        initialRouteCapacity={readIngressCapacity(routes)}
        initialBindingCapacity={readIngressCapacity(bindings)}
        initialRegistrationCapacity={readIngressCapacity(registration)}
        shopifyIngestOrigin={sources.shopify_ingest_origin}
        goCustomEnabled={sources.go_custom_enabled}
        initialRoutes={routes.routes}
        initialBindings={bindings.bindings}
        initialKeys={registration.keys}
      />
      {localPreview && <LocalPreviewGuide projectId={projectId} sources={sources.sources} />}
    </div>
  );
}
