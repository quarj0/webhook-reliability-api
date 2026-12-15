"use client";

import Link from "next/link";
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
      <section className="workspace-card">
        <div className="workspace-card-head">
          <div>
            <h2>Delivery Parameters</h2>
            <p>Choose an active destination for a synthetic, signed test. This does not replay an existing event.</p>
          </div>
        </div>
        {destinations.length ? (
          <form className="workspace-form-grid" onSubmit={(event) => {
            event.preventDefault();
            if (destination && !testing) setTesting(destination);
          }}>
            <label className="workspace-field">
              <span>Destination</span>
              <select required disabled={Boolean(testing)} value={selected}
                onChange={(event) => setSelected(event.target.value)}>
                <option value="">Choose a destination</option>
                {destinations.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
            </label>
            <div className="workspace-actions workspace-full">
              <button className="workspace-button" type="submit" disabled={!destination || Boolean(testing)}>Review signed test</button>
              <Link className="workspace-back" href={base + "/events"}>Delivery logs</Link>
            </div>
          </form>
        ) : <p className="workspace-muted">No active destinations on this page. <Link href={base + "/destinations"}>Manage destinations</Link>.</p>}
      </section>
      {testing && <DestinationTestStep key={testing.id} projectId={projectId} destination={testing} onDone={() => setTesting(null)} />}
    </>
  );
}
