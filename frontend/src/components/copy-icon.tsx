"use client";

import { useEffect, useRef, useState } from "react";
import { Check, Copy } from "lucide-react";

type Props = { label: string; className?: string; autoFocus?: boolean } &
  ({ value: string; targetId?: never } | { targetId: string; value?: never });

export function CopyIcon({ label, value, targetId, className = "", autoFocus }: Props) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  async function copy() {
    if (timer.current) clearTimeout(timer.current);
    try {
      const text = value ?? document.getElementById(targetId ?? "")?.textContent;
      if (text == null || !text.length) throw new Error("Nothing to copy");
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch { setState("failed"); }
    timer.current = setTimeout(() => setState("idle"), 1800);
  }
  return <span className="hs-copy-control">
    <button type="button" className={"hs-copy-icon " + className} aria-label={label}
      title={state === "copied" ? "Copied" : label} autoFocus={autoFocus}
      onClick={() => void copy()}>
      {state === "copied" ? <Check size={17} aria-hidden="true"/> : <Copy size={17} aria-hidden="true"/>}
    </button>
    <span className="sr-only" role="status">{state === "copied" ? "Copied to clipboard." : state === "failed" ? "Could not copy. Select the text and copy it manually." : ""}</span>
    {state === "failed" && <span className="hs-copy-error" aria-hidden="true">Copy failed</span>}
  </span>;
}
