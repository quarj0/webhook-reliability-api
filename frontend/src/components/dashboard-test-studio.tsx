"use client";

import Link from "next/link";
import { Send } from "lucide-react";
import { DashboardStudioPanels } from "@/components/dashboard-studio-panels";
import { useState } from "react";
import { DestinationTestStep } from "@/components/destination-test-step";
import type { Destination } from "@/lib/types";

export function DashboardTestStudio({ projectId, destinations }: {
  projectId: string;
  destinations: Destination[];
}) {
  const [selected, setSelected] = useState("");
  const [testing, setTesting] = useState<Destination | null>(null);
  const destination = destinations.find((item) => item.id === selected);
  const base = "/dashboard/projects/" + projectId;
  return (
    <>
      <DashboardStudioPanels parameters={
        <form className="hs-studio-form" onSubmit={(event) => {
          event.preventDefault();
          if (destination && !testing) setTesting(destination);
        }}>
          <label className="workspace-field">
            <span>Target Destination</span>
            <select aria-label="Destination" required disabled={Boolean(testing) || destinations.length === 0}
              value={selected} onChange={(event) => setSelected(event.target.value)}>
              <option value="">{destinations.length ? "Choose a destination" : "No destinations"}</option>
              {destinations.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>
          {destinations.length === 0 && <p className="workspace-muted">No active destinations on this page. <Link href={base + "/destinations"}>Manage destinations</Link>.</p>}
          <label className="workspace-field"><span>Originating Source</span><select disabled><option>Unavailable for Live signed tests</option></select></label>
          <label className="workspace-field"><span>Event Type</span><input disabled placeholder="Set by the signed-test API" /></label>
          <label className="workspace-field"><span>Simulated Receiver Response</span><select disabled><option>Unavailable in Live Mode</option></select></label>
          <button className="hs-studio-review" type="submit" disabled={!destination || Boolean(testing)}><Send size={14} aria-hidden="true" /> Review signed test</button>
          <Link className="workspace-back" href={base + "/events"}>Delivery logs</Link>
        </form>
      } payload={<>
        <textarea id="hs-studio-payload-editor" rows={14} disabled placeholder="Custom payload editing is unavailable for Live signed tests." />
        <p>The signed-test API generates the JSON payload. The real receiver determines the response.</p>
      </>} />
      {testing && <DestinationTestStep key={testing.id} projectId={projectId} destination={testing} onDone={() => setTesting(null)} />}
    </>
  );
}
