import type { Metadata } from "next";
import { sessionToken } from "@/lib/session";
import Dashboard from "@/components/new-dashboard/dashboard";
import "@/components/new-dashboard/dashboard.css";

export const metadata: Metadata = {
  title: "Dashboard",
  robots: { index: false, follow: false },
};

export default async function DashboardPage() {
  const authenticated = Boolean(await sessionToken());
  return (
    <Dashboard
      initialEnvironment={authenticated ? "Production" : "Testing"}
      authenticated={authenticated}
    />
  );
}
