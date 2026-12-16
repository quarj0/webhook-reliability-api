import "@/styles/dashboard-reference.css";
import { createHmac } from "node:crypto";
import { redirect } from "next/navigation";
import DashboardSandbox from "@/components/dashboard-sandbox/dashboard";
import { sessionToken } from "@/lib/session";

export const dynamic = "force-dynamic";
export const metadata = { title: "Dashboard test mode", robots: { index: false, follow: false } };

export default async function DashboardTestModePage() {
  const token = await sessionToken();
  if (!token) redirect("/login");
  // The browser gets only an opaque namespace, not the bearer token or any
  // live account identity. A different signed session cannot reuse this store.
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET;
  if (!secret) redirect("/login");
  const storageScope = createHmac("sha256", secret)
    .update("hookstride:test-mode-storage:v1\0")
    .update(token)
    .digest("hex");
  return <DashboardSandbox key={storageScope} storageScope={storageScope} />;
}
