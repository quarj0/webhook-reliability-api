import "@/styles/dashboard-reference.css";
import { redirect } from "next/navigation";
import DashboardSandbox from "@/components/dashboard-sandbox/dashboard";
import { sessionToken } from "@/lib/session";

export const dynamic = "force-dynamic";
export const metadata = { title: "Dashboard test mode", robots: { index: false, follow: false } };

export default async function DashboardTestModePage() {
  const token = await sessionToken();
  if (!token) redirect("/login");
  return <DashboardSandbox />;
}
