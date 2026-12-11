"use client";

import Link from "next/link";
import { ChevronRight } from "lucide-react";
import { usePathname, useSearchParams } from "next/navigation";
import type { Project } from "@/lib/types";

/** Django's topbar names the active project rather than repeating Hookstride. */
export function WorkspaceTitle({ projects }: { projects: Project[] }) {
  const pathname = usePathname();
  const query = useSearchParams();
  const match = pathname.match(
    /^\/dashboard\/projects\/([a-f\d-]{36})(?:\/|$)/i,
  );
  const id = match?.[1] ?? query.get("project");
  const project = (id ? projects.find(item => item.id.toLowerCase() === id.toLowerCase()) : undefined)
    ?? (!match && pathname !== "/dashboard" ? projects[0] : projects.length === 1 ? projects[0] : undefined);
  return project ? (
    <>
      <Link href={"/dashboard?workspace=" + encodeURIComponent(project.account_id)}>
        {project.account_name}
      </Link>
      <ChevronRight size={14} aria-hidden="true" />
      <strong>{project.name}</strong>
    </>
  ) : (
    <strong>Workspace</strong>
  );
}
