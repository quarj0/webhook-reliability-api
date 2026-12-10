"use client";

import { useState } from "react";

export function InventoryUrlCopy({ url }: { url: string }) {
  const [message, setMessage] = useState("");
  return <div>
    <code aria-label="Incoming webhook URL">{url}</code>{" "}
    <button className="workspace-button workspace-button-alt" type="button" onClick={async () => {
      try {
        await navigator.clipboard.writeText(url);
        setMessage("Webhook URL copied.");
      } catch {
        setMessage("Could not copy. Select the URL to copy it manually.");
      }
    }}>Copy URL</button>
    <p role="status">{message}</p>
  </div>;
}
