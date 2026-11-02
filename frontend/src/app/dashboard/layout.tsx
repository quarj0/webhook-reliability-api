import Link from "next/link";
import { redirect } from "next/navigation";
import type { ReactNode } from "react";

import { LogoutButton } from "@/components/logout-button";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const dynamic = "force-dynamic";

type Membership = { account_name?: string; role?: string };
type Profile = { email?: string; memberships?: Membership[] };

export default async function DashboardLayout({ children }: { children: ReactNode }) {
  const token = await sessionToken();
  if (!token) redirect("/login");

  let response: Response;
  try {
    response = await djangoFetch("/control/v1/me/", {}, token);
  } catch {
    return <main className="wrap py-24"><p className="error">The backend is unavailable.</p></main>;
  }
  if (response.status === 401 || response.status === 403) redirect("/login");
  if (!response.ok) {
    return <main className="wrap py-24"><p className="error">Could not load the developer console.</p></main>;
  }

  const profile = (await response.json()) as Profile;
  const workspace = profile.memberships?.[0]?.account_name || "Hookstride";

  return (
    <div className="hs-console-shell">
      <aside className="hs-console-sidebar" aria-label="Workspace sidebar">
        <Link className="hs-console-brand" href="/dashboard" aria-label="Hookstride dashboard">
          <span className="hs-console-mark">W<span>.</span></span>
          <strong>HOOKSTRIDE<small>WORKSPACE</small></strong>
        </Link>
        <div className="hs-sidebar-body">
          <span className="hs-side-label">WORKSPACE</span>
          <div className="hs-sidebar-workspace">
            <span className="hs-workspace-avatar">{workspace.slice(0, 1).toUpperCase()}</span>
            <span>{workspace}<small>Developer console</small></span>
          </div>
          <nav className="hs-sidebar-links" aria-label="Workspace navigation">
            <Link href="/dashboard">⌂ <span>Overview</span></Link>
            <Link href="/dashboard">▦ <span>Projects</span></Link>
            <Link href="/docs">▤ <span>Documentation</span></Link>
          </nav>
        </div>
        <div className="hs-sidebar-bottom">
          <span className="hs-account-email">{profile.email || "Signed in"}</span>
          <LogoutButton />
        </div>
      </aside>
      <div className="hs-console-content">
        <header className="hs-console-topbar">
          <div><span>YOUR WORKSPACE</span><strong>{workspace}</strong></div>
          <div className="hs-topbar-links"><Link href="/docs">API docs ↗</Link><Link href="/">Website ↗</Link></div>
        </header>
        <main id="main" className="hs-console-main">{children}</main>
      </div>
    </div>
  );
}
