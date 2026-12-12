"use client";

import { useEffect, useState, useTransition } from "react";
import { useRouter } from "next/navigation";

export function DashboardUnavailable({ transient, scope = "console" }: {
  transient: boolean;
  scope?: "console" | "project";
}) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [attempts, setAttempts] = useState(0);
  const automatic = scope === "console" && transient;

  useEffect(() => {
    if (!automatic || pending || attempts >= 6) return;
    let started = false;
    function reconnect() {
      if (started || document.visibilityState !== "visible") return;
      started = true;
      window.clearTimeout(timer);
      setAttempts((count) => count + 1);
      startTransition(() => router.refresh());
    }
    const timer = window.setTimeout(reconnect, 5000 + Math.floor(Math.random() * 2000));
    // Hidden tabs do not send recovery traffic; resume once when visible.
    document.addEventListener("visibilitychange", reconnect);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", reconnect);
    };
  }, [automatic, pending, attempts, router]);

  if (scope === "project") {
    return (
      <section className="workspace-card" aria-labelledby="project-unavailable-title" aria-busy={pending}>
        <h1 id="project-unavailable-title">{transient ? "Project temporarily unavailable" : "Could not load this project"}</h1>
        <p className="workspace-muted" role="status">
          {pending ? "Reloading project…" : "Try again to reload the overview."}
        </p>
        <button type="button" className="workspace-button" disabled={pending}
          onClick={() => startTransition(() => router.refresh())}>
          {pending ? "Reloading…" : "Try again"}
        </button>
      </section>
    );
  }

  return (
    <main className="wrap py-24">
      <section className="error" role="status" aria-live="polite">
        <p>{transient ? "The developer console is temporarily unavailable." : "Could not load the developer console."}</p>
        {transient && attempts < 6 ? <p>Reconnecting automatically. Your session has not been cleared.</p> : null}
        <button
          type="button"
          className="btn"
          disabled={pending}
          onClick={() => startTransition(() => router.refresh())}
        >
          {pending ? "Reconnecting…" : "Try again"}
        </button>
      </section>
    </main>
  );
}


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
