import Link from "next/link";
import { ExternalLink, UserCog } from "lucide-react";
import "@/styles/dashboard.css";
import "@/styles/dashboard-reference.css";
import { redirect } from "next/navigation";
import type { ReactNode } from "react";
import type { Metadata } from "next";
import { CustomerAnnouncements } from "@/components/customer-announcements";
import { LogoutButton } from "@/components/logout-button";
import { DashboardTopbar } from "@/components/dashboard-frame";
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
  const me = response.data;
  const projects = projectsUnavailable ? [] : projectResponse?.data ?? [];
  return (
    <div className="console-shell hs-dashboard">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <DashboardSidebar
        email={me.email}
        projects={projects}
        projectsUnavailable={projectsUnavailable}
        memberships={me.memberships ?? []}
        supportStaff={Boolean(me.support_staff)}
      />
      <div className="console-content">
        <DashboardTopbar heading={<WorkspaceTitle projects={projects} inventoryAvailable={!projectsUnavailable} />} actions={<>
          <DashboardQuickActions projects={projects} inventoryAvailable={!projectsUnavailable} />
          <Link href="/dashboard/account" className="hs-console-account hidden items-center sm:inline-flex" aria-label="Account Settings">
            <UserCog size={14} aria-hidden="true" /><span className="max-w-[120px] truncate">{me.email}</span>
          </Link>
          <ThemeToggle className="console-theme-toggle" />
          <Link className="hs-console-docs" href="/docs">API docs <ExternalLink size={13} aria-hidden="true" /></Link>
          <span className="hs-mobile-signout"><LogoutButton /></span>
        </>} />
        <main id="main" tabIndex={-1} className="console-main hs-reference-main">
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
