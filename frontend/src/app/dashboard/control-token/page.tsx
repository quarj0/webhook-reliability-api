import { redirect } from "next/navigation";

export default async function LegacySettingsPage({ searchParams }: { searchParams: Promise<{ project?: string }> }) {
  const { project } = await searchParams;
  redirect("/dashboard/account?tab=tokens" + (project ? "&project=" + encodeURIComponent(project) : ""));
}
