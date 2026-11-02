import Link from "next/link";
import { redirect } from "next/navigation";
import type { ReactNode } from "react";

import { LogoutButton } from "@/components/logout-button";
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

  return <div className="min-h-screen">
    <header className="wrap console-nav">
      <Link href="/" className="brand mr-auto">HOOKSTRIDE<span>.</span></Link>
      <Link className="text-sm" href="/dashboard">Projects</Link>
      <Link className="text-sm" href="/docs">Docs</Link>
      <LogoutButton />
    </header>
    <div className="wrap py-11">{children}</div>
  </div>;
}
