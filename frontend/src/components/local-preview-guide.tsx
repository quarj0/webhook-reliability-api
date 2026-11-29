"use client";

import { useState } from "react";
import type { IncomingSource } from "@/lib/console-entities";
import { eligiblePreviewSource, previewCommand } from "@/lib/local-preview";

export function LocalPreviewGuide({ projectId, sources }: {
  projectId: string;
  sources: IncomingSource[];
}) {
  const [sourceId, setSourceId] = useState("");
  const [notice, setNotice] = useState("");
  const eligible = sources.filter(eligiblePreviewSource);
  const selected = eligible.find(source => source.id === sourceId);
  const command = selected ? previewCommand(projectId, selected.id) : null;

  async function copy() {
    if (!command) return;
    try {
      await navigator.clipboard.writeText(command);
      setNotice("Listener command copied.");
    } catch {
      setNotice("Clipboard unavailable. Select and copy the command.");
    }
  }

  return (
    <section className="workspace-card incoming-test-panel" aria-labelledby="local-preview-heading">
      <div className="workspace-card-head">
        <div>
          <p className="incoming-section-label">DEVELOPMENT PREVIEW</p>
          <h2 id="local-preview-heading">Test incoming webhooks locally</h2>
          <p>Preview newly verified events on your own machine without creating a public destination.</p>
        </div>
      </div>
      <p className="muted">
        Requires a development CLI build with the listen command, a signed-in developer
        or owner, and an active supported test source. This is not historical replay
        or production delivery. Refresh after creating or changing a source.
      </p>
      {eligible.length ? (
        <>
          <label className="block">
            <span className="mb-2 block text-sm">Development source</span>
            <select className="field" value={sourceId} onChange={event => {
              setSourceId(event.target.value); setNotice("");
            }}>
              <option value="">Choose a test source</option>
              {eligible.map(source => <option key={source.id} value={source.id}>{source.name}</option>)}
            </select>
          </label>
          <p className="mt-3">Start your local HTTP receiver at <code>127.0.0.1:8000/webhooks</code>,
            then run the listener in an authenticated development terminal.</p>
          {command && (
            <div className="incoming-sample">
              <div className="incoming-inline-heading">
                <h3>Listener command</h3>
                <button type="button" className="workspace-button workspace-button-alt" onClick={() => void copy()}>
                  Copy command
                </button>
              </div>
              <pre style={{ maxWidth: "100%", overflowX: "auto" }}><code>{command}</code></pre>
            </div>
          )}
        </>
      ) : <p>No supported active sources are available for local preview. Choose a supported development source and refresh.</p>}
      {notice && <p role="status" className="muted">{notice}</p>}
      <p className="incoming-security-note">
        Use dedicated test data. The local listener receives a new JSON envelope,
        not the original provider signature or authorization headers. Deduplicate by
        the stable event ID. Sessions expire, and overload can stop a preview.
        Preview delivery does not add a separate usage charge; normal ingress usage still applies.
      </p>
    </section>
  );
}
