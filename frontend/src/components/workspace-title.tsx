"use client";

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
    : projects.length === 1
      ? projects[0]
      : undefined;
  return <strong>{project?.name ?? "Hookstride"}</strong>;
}
