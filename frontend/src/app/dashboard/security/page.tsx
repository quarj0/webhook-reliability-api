import { redirect } from "next/navigation";

export default async function LegacySettingsPage({ searchParams }: { searchParams: Promise<{ project?: string }> }) {
  const { project } = await searchParams;
  redirect("/dashboard/account?tab=security" + (project ? "&project=" + encodeURIComponent(project) : ""));
}
