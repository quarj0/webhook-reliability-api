"use client";

import { useEffect, useId, useRef, type ReactNode } from "react";
import { X } from "lucide-react";

export function DestinationRegistrationDialog({ onCancel, busy = false, children, wide = false }: {
  onCancel: () => void; busy?: boolean; children: ReactNode; wide?: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    const opener = document.activeElement;
    if (!element.open) element.showModal();
    return () => {
      if (element.open) element.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, []);
  return (
    <dialog ref={dialog} aria-labelledby={title} aria-busy={busy}
      onCancel={event => { event.preventDefault(); if (!busy) onCancel(); }}
      className={"m-auto max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] overflow-y-auto rounded-xl border border-zinc-300 bg-white p-4 text-zinc-900 backdrop:bg-black/75 sm:p-5 [html[data-theme=dark]_&]:border-zinc-800 [html[data-theme=dark]_&]:bg-[#111113] [html[data-theme=dark]_&]:text-zinc-100 " + (wide ? "max-w-2xl" : "max-w-md")}>
      <div className="mb-4 flex items-center justify-between gap-3">
        <h2 id={title} className="text-sm font-semibold">Register Outbound Destination</h2>
        <button type="button" disabled={busy} onClick={onCancel} aria-label="Close"
          className="rounded p-2 text-zinc-500 hover:bg-zinc-500/10 disabled:opacity-50"><X size={16} aria-hidden="true" /></button>
      </div>
      {children}
    </dialog>
  );
}
