import Link from "next/link";
import { ExternalLink } from "lucide-react";
import "@/styles/dashboard.css";
import "@/styles/dashboard-reference.css";
import { headers } from "next/headers";
import { redirect } from "next/navigation";
import type { ReactNode } from "react";
import type { Metadata } from "next";
import { CustomerAnnouncements } from "@/components/customer-announcements";
import { LogoutButton } from "@/components/logout-button";
import { DashboardSidebar } from "@/components/dashboard-sidebar";
import { DashboardQuickActions, WorkspaceTitle } from "@/components/workspace-title";
import { ThemeToggle } from "@/components/theme-toggle";
import { dashboardProfile, dashboardProjects } from "@/lib/dashboard-data";
import { sessionToken } from "@/lib/session";
import { DashboardUnavailable, ProjectInventoryUnavailable } from "@/components/dashboard-unavailable";
import { isTransientDashboardStatus } from "@/lib/dashboard-read-retry";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Dashboard",
  robots: { index: false, follow: false },
};

export default async function DashboardLayout({
  children,
}: {
  children: ReactNode;
}) {
  const token = await sessionToken();
  if (!token) redirect("/login");
  let response: Awaited<ReturnType<typeof dashboardProfile>>;
  let projectResponse: Awaited<ReturnType<typeof dashboardProjects>> | null;
  try {
    [response, projectResponse] = await Promise.all([
      dashboardProfile(token),
      dashboardProjects(token).catch(() => null),
    ]);
  } catch {
    return <DashboardUnavailable transient />;
  }
  if (response.status === 401 || response.status === 403) redirect("/login");
  if (!response.data)
    return <DashboardUnavailable transient={isTransientDashboardStatus(response.status)} />;
  // The profile is the authentication boundary. Inventory is an independent
  // read: never replace the authenticated shell with an outage page for it.
  if (projectResponse?.status === 401) redirect("/login");
  const projectsUnavailable = !projectResponse || projectResponse.status !== 200 || !Array.isArray(projectResponse.data);
  const host = (await headers()).get("host")?.split(":")[0].toLowerCase();
  const environment = host === "hookstride.com" || host === "www.hookstride.com"
    ? "Production"
    : host === "hookstride-dev.quarjoba.workers.dev" || host === "dev.hookstride.com" || host === "localhost" || host === "127.0.0.1"
      ? "Testing"
      : "Current deployment";
  const me = response.data;
  const projects = projectsUnavailable ? [] : projectResponse?.data ?? [];
  return (
    <div className="console-shell hs-dashboard">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <DashboardSidebar
        email={me.email}
        environment={environment}
        workspaceName={me.memberships?.[0]?.account_name}
        projects={projects}
        projectsUnavailable={projectsUnavailable}
        memberships={me.memberships ?? []}
        supportStaff={Boolean(me.support_staff)}
      />
      <div className="console-content">
        <header className="console-topbar">
          <div className="hs-console-context">
            <WorkspaceTitle projects={projects} />
          </div>
          <div className="topbar-links">
            <DashboardQuickActions projects={projects} />
            <ThemeToggle className="console-theme-toggle" />
            <Link href="/docs">API docs <ExternalLink size={13} aria-hidden="true" /></Link>
            <span className="hs-mobile-signout"><LogoutButton /></span>
          </div>
        </header>
        <main id="main" tabIndex={-1} className="console-main">
          <CustomerAnnouncements />
          {projectsUnavailable && <ProjectInventoryUnavailable />}
          {children}
          <footer className="console-footer">
            <span>Hookstride</span>
            <span>
              Need help? <Link href="/docs">Browse the docs ↗</Link>
            </span>
          </footer>
        </main>
      </div>
    </div>
  );
}
