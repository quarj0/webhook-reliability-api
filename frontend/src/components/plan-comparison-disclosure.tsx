"use client";

import { useEffect, useRef, type ReactNode } from "react";

const PLAN_COMPARISON_ID = "plan-comparison";

export function PlanComparisonDisclosure({ children }: { children: ReactNode }) {
  const details = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    function revealLinkedComparison() {
      if (window.location.hash === "#" + PLAN_COMPARISON_ID && details.current) {
        details.current.open = true;
      }
    }
    revealLinkedComparison();
    window.addEventListener("hashchange", revealLinkedComparison);
    return () => window.removeEventListener("hashchange", revealLinkedComparison);
  }, []);

  return (
    <details id={PLAN_COMPARISON_ID} className="pricing-comparison" tabIndex={-1} ref={details}>
      {children}
    </details>
  );
}
