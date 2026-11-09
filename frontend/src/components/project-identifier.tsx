"use client";

import { useState } from "react";
import toast from "react-hot-toast";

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
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(id);
      setCopied(true);
      toast.success("Project ID copied.");
    } catch {
      toast.error("Could not copy. Select the Project ID text manually.");
    }
  }

  return (
    <div
      className={`flex min-w-0 max-w-full flex-wrap items-center gap-x-2 gap-y-1 text-xs ${className}`}
      aria-label="Project ID"
    >
      <span className="muted">Project ID</span>
      <code className="min-w-0 select-all break-all font-mono">{id}</code>
      <button
        type="button"
        className="step-link underline underline-offset-2"
        aria-label={name ? `Copy Project ID for ${name}` : "Copy Project ID"}
        onClick={() => void copy()}
      >
        {copied ? "Copied" : "Copy ID"}
      </button>
    </div>
  );
}
