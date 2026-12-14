"use client";
import { CopyIconButton } from "@/components/copy-icon-button";



/** Project identifiers are ordinary resource IDs, never credentials. */
export function ProjectIdentifier({
  id,
  name,
  className = "",
}: {
  id: string;
  name?: string;
  className?: string;
}) {
  return (
    <div
      className={`flex min-w-0 max-w-full flex-wrap items-center gap-x-2 gap-y-1 text-xs ${className}`}
      aria-label="Project ID"
    >
      <span className="muted">Project ID</span>
      <code className="min-w-0 select-all break-all font-mono">{id}</code>
      <CopyIconButton value={id} label={name?`Copy Project ID for ${name}`:"Copy Project ID"}/>
    </div>
  );
}
