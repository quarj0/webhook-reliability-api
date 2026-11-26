import Link from "next/link";
import { redirect } from "next/navigation";
import type { ReactNode } from "react";
import type { Metadata } from "next";
import { LogoutButton } from "@/components/logout-button";
import { DashboardSidebar } from "@/components/dashboard-sidebar";
import { WorkspaceTitle } from "@/components/workspace-title";
import { ThemeToggle } from "@/components/theme-toggle";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";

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
  let response: Response;
  let projectResponse: Response | null = null;
  try {
    [response, projectResponse] = await Promise.all([
      djangoFetch("/control/v1/me/", {}, token),
      djangoFetch("/control/v1/projects/", {}, token).catch(() => null),
    ]);
  } catch {
    return (
      <main className="wrap py-24">
        <p className="error">The backend is unavailable.</p>
      </main>
    );
  }
  if (response.status === 401 || response.status === 403) redirect("/login");
  if (!response.ok)
    return (
      <main className="wrap py-24">
        <p className="error">Could not load the developer console.</p>
      </main>
    );
  const me = (await response.json()) as {
    email?: string;
    support_staff?: boolean;
    memberships?: { account_name?: string }[];
  };
  const projects: Project[] = projectResponse?.ok
    ? ((await projectResponse.json()) as Project[])
    : [];
  return (
    <div className="console-shell">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <DashboardSidebar
        email={me.email}
        workspaceName={me.memberships?.[0]?.account_name}
        projects={projects}
        supportStaff={Boolean(me.support_staff)}
      />
      <div className="console-content">
        <header className="console-topbar">
          <div>
            <span className="topbar-eyebrow">YOUR WORKSPACE</span>
            <WorkspaceTitle projects={projects} />
          </div>
          <div className="topbar-links">
            <ThemeToggle className="console-theme-toggle" />
            <Link href="/docs">API docs ↗</Link>
            <LogoutButton />
          </div>
        </header>
        <main id="main" tabIndex={-1} className="console-main">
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
