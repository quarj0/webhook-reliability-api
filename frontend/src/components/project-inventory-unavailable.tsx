"use client";

import { useRouter } from "next/navigation";
import { useTransition } from "react";

// Manual retry only: avoid amplifying a partial backend outage across tabs.
export function ProjectInventoryUnavailable() {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  return (
    <section className="workspace-card mb-4" aria-labelledby="project-inventory-unavailable" aria-busy={pending}>
      <h2 id="project-inventory-unavailable">Project list unavailable</h2>
      <p className="workspace-muted" role="status">
        {pending ? "Reloading project list…" : "Your account remains signed in. Project navigation may be limited until the service recovers."}
      </p>
      <button type="button" className="workspace-button workspace-button-alt" disabled={pending}
        onClick={() => startTransition(() => router.refresh())}>
        {pending ? "Reloading…" : "Reload project list"}
      </button>
    </section>
  );
}
