import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { IncomingManager } from "@/components/incoming-manager";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { Destination, PageResult, Project } from "@/lib/types";
import type {
  IncomingBinding,
  IncomingRegistrationKey,
  IncomingRoute,
  IncomingSource,
} from "@/lib/console-entities";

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
            <h1>Could not load incoming connections</h1>
            <p>
              The source and routing information could not be retrieved. This
              may be temporary, or the incoming gateway may be disabled for this
              environment. Existing outgoing destinations are unaffected.
            </p>
          </div>
        </header>
        <section className="workspace-card">
          <h2>Try again or continue with outgoing events</h2>
          <p>
            Reload this page to try again. If the problem continues, contact
            support with your project name and the time of the error. Do not
            include credentials.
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
      responses[2].json() as Promise<{ sources: IncomingSource[] }>,
      responses[3].json() as Promise<{ routes: IncomingRoute[] }>,
      responses[4].json() as Promise<{ bindings: IncomingBinding[] }>,
      responses[5].json() as Promise<{ keys: IncomingRegistrationKey[] }>,
    ]);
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
        canManage={["owner", "admin", "developer"].includes(project.role ?? "")}
        destinations={destinations.results}
        initialSources={sources.sources}
        initialRoutes={routes.routes}
        initialBindings={bindings.bindings}
        initialKeys={registration.keys}
      />
    </div>
  );
}
