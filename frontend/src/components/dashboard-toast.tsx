"use client";

import { CheckCircle2, X } from "lucide-react";

type DashboardToastProps = {
  toast: { title: string; message: string } | null;
  onDismiss: () => void;
};

/** The live and restored dashboards share the viewport-centered notification. */
export function DashboardToast({ toast, onDismiss }: DashboardToastProps) {
  if (!toast) return null;
  return (
    <div
      data-testid="dashboard-toast"
      className="hs-dashboard-toast fixed left-1/2 -translate-x-1/2 z-50 bg-[#141417] border border-zinc-700/90 shadow-2xl rounded-xl p-3.5 flex items-start gap-3"
      style={{
        top: "calc(env(safe-area-inset-top, 0px) + 1.25rem)",
        width: "max-content",
        maxWidth: "min(24rem, calc(100vw - 2.5rem))",
        overflowWrap: "anywhere",
      }}
    >
      <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" aria-hidden="true" />
      <div role="status" aria-atomic="true" className="min-w-0 text-xs">
        <p className="font-semibold text-zinc-100">{toast.title}</p>
        <p className="text-zinc-400 mt-0.5 leading-relaxed">{toast.message}</p>
      </div>
      <button
        type="button"
        onClick={onDismiss}
        aria-label="Dismiss notification"
        className="shrink-0 text-zinc-500 hover:text-zinc-300 cursor-pointer"
      >
        <X className="w-3.5 h-3.5" aria-hidden="true" />
      </button>
    </div>
  );
}
