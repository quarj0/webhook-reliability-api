"use client";

import { useEffect, useState } from "react";
import { DeliveryContractForm } from "@/components/delivery-contract-form";
import { parseDeliveryContract, type DeliveryContract } from "@/lib/delivery-contract";
import type { Destination } from "@/lib/types";

export function DestinationSetupContract({ projectId, destination, onContinue, onFinishLater }: {
  projectId: string;
  destination: Destination;
  onContinue: () => void;
  onFinishLater: () => void;
}) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<DeliveryContract | "unavailable" | "unsupported" | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 5000);
    void (async () => {
      try {
        const response = await fetch(`/api/control/projects/${projectId}/destinations/${destination.id}/delivery`, {
          cache: "no-store", signal: controller.signal,
        });
        const state = response.ok ? parseDeliveryContract(await response.json(), destination.id) : null;
        if (!controller.signal.aborted) setResult(state ?? (response.status === 404 ? "unsupported" : "unavailable"));
      } catch {
        if (!controller.signal.aborted) setResult("unavailable");
      } finally {
        window.clearTimeout(timer);
      }
    })();
    // A deadline must also settle the loading view if the adapter ignores abort.
    const onAbort = () => setResult("unavailable");
    controller.signal.addEventListener("abort", onAbort);
    return () => {
      controller.signal.removeEventListener("abort", onAbort);
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [projectId, destination.id, attempt]);

  if (result && typeof result === "object") return (
    <DeliveryContractForm initial={result} projectId={projectId} destinationId={destination.id}
      onSaved={onContinue} onFinishLater={onFinishLater} />
  );
  return (
    <section className="workspace-card" aria-label="Configure destination delivery">
      <p className="incoming-section-label">STEP 03–04 · CONFIGURE DELIVERY</p>
      <h2>Configure {destination.name}</h2>
      <p className="workspace-muted" role="status">{result === null ? "Loading current delivery settings…" :
        result === "unsupported" ? "Delivery contract configuration is not available for this receiver." :
        "Delivery settings could not be confirmed. Retry before testing."}</p>
      <div className="workspace-actions mt-3">
        {result !== null && <button type="button" className="workspace-button workspace-button-alt" onClick={() => {
          setResult(null); setAttempt(value => value + 1);
        }}>Retry settings</button>}
        {result === "unsupported" && <button type="button" className="workspace-button" onClick={onContinue}>Continue to test →</button>}
        <button type="button" className="workspace-button workspace-button-alt" onClick={onFinishLater}>Finish setup later</button>
      </div>
    </section>
  );
}
