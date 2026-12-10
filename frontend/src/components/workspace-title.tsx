"use client";

import Link from "next/link";
import { ChevronRight } from "lucide-react";
import { usePathname } from "next/navigation";
import type { Project } from "@/lib/types";

/** Django's topbar names the active project rather than repeating Hookstride. */
export function WorkspaceTitle({ projects }: { projects: Project[] }) {
  const pathname = usePathname();
  const match = pathname.match(
    /^\/dashboard\/projects\/([a-f\d-]{36})(?:\/|$)/i,
  );
  const project = match
    ? projects.find((item) => item.id.toLowerCase() === match[1].toLowerCase())
    : undefined;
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
