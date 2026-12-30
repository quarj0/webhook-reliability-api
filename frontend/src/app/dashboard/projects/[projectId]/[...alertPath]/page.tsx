import { notFound, redirect } from "next/navigation";
import { requireDashboardSession } from "@/lib/dashboard-session";
import { alertLink } from "@/lib/alert-link";

export default async function AlertLinkPage({params}: {
  params: Promise<{projectId:string;alertPath:string[]}>;
}) {
  const {projectId,alertPath}=await params;
  const path="/dashboard/projects/"+projectId+"/"+alertPath.join("/");
  const link=alertLink(path);
  if(!link) notFound();
  await requireDashboardSession(path);
  redirect("/dashboard?"+new URLSearchParams(link));
}
