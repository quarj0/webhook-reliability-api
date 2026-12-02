"use client";

import { useEffect, useState, useTransition } from "react";
import { useRouter } from "next/navigation";

export function DashboardUnavailable({ transient }: { transient: boolean }) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [attempts, setAttempts] = useState(0);

  useEffect(() => {
    if (!transient || pending || attempts >= 6) return;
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
