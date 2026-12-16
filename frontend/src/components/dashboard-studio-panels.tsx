import type { ReactNode } from "react";

export function DashboardStudioPanels({ parameters, payload }: { parameters: ReactNode; payload: ReactNode }) {
  return <div className="hs-studio-grid">
    <section className="hs-studio-parameters" aria-label="Delivery Parameters">
      <h2>Delivery Parameters</h2>
      {parameters}
    </section>
    <section className="hs-studio-payload" aria-label="JSON Event Payload">
      <header><label htmlFor="hs-studio-payload-editor">JSON Event Payload</label><span>Auto-signed with HMAC-SHA256</span></header>
      {payload}
    </section>
  </div>;
}
