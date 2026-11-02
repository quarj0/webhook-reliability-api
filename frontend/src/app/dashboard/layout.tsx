import Link from "next/link";
import { redirect } from "next/navigation";
import type { ReactNode } from "react";
import { LogoutButton } from "@/components/logout-button";
import { DashboardSidebar } from "@/components/dashboard-sidebar";
import { ThemeToggle } from "@/components/theme-toggle";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function DashboardLayout({ children }: { children: ReactNode }) {
  const token = await sessionToken();
  if (!token) redirect("/login");
  let response: Response;
  try { response = await djangoFetch("/control/v1/me/", {}, token); }
  catch { return <main className="wrap py-24"><p className="error">The backend is unavailable.</p></main>; }
  if (response.status === 401 || response.status === 403) redirect("/login");
  if (!response.ok) return <main className="wrap py-24"><p className="error">Could not load the developer console.</p></main>;
  const me = await response.json() as { email?: string; memberships?: {account_name?: string}[] };
  return <div className="console-shell">
    <a className="skip" href="#main">Skip to content</a>
    <DashboardSidebar email={me.email} workspaceName={me.memberships?.[0]?.account_name}/>
    <div className="console-content">
      <header className="console-topbar"><div><span className="topbar-eyebrow">YOUR WORKSPACE</span><strong>Hookstride</strong></div>
        <div className="topbar-links"><ThemeToggle className="console-theme-toggle" /><Link href="/docs">API docs ↗</Link><LogoutButton/></div>
      </header>
      <main id="main" className="console-main workspace-main">
        {children}
        <footer className="console-footer"><span>Hookstride</span><span>Need help? <Link href="/docs">Browse the docs ↗</Link></span></footer>
      </main>
    </div>
  </div>;
}
