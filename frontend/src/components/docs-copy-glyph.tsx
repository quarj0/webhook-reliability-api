"use client";

import React from "react";
import { Check, Copy, X } from "lucide-react";

export function DocsCopyGlyph({
  state = "idle",
  className = "h-3.5 w-3.5",
}: {
  state?: "idle" | "copied" | "failed";
  className?: string;
}) {
  if (state === "copied") {
    return <Check className={`${className} text-emerald-400`} aria-hidden="true" />;
  }
  if (state === "failed") {
    return <X className={`${className} text-rose-400`} aria-hidden="true" />;
  }
  return <Copy className={className} aria-hidden="true" />;
}