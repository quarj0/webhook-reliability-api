"use client";

import { useEffect, useState, useTransition } from "react";
import { useRouter } from "next/navigation";

export function DashboardUnavailable({ transient }: { transient: boolean }) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [attempts, setAttempts] = useState(0);

  useEffect(() => {
    if (!transient || pending || attempts >= 6) return;
    const timer = window.setTimeout(() => {
      if (document.visibilityState !== "visible") return;
      setAttempts((count) => count + 1);
      startTransition(() => router.refresh());
    }, 5000);
    // A hidden tab should not send recovery requests. Resume on return.
    function onVisible() {
      if (document.visibilityState !== "visible") return;
      window.clearTimeout(timer);
      setAttempts((count) => count + 1);
      startTransition(() => router.refresh());
    }
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [transient, pending, attempts, router]);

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
