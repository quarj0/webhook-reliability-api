"use client";
import { useState } from "react";

export function AcquisitionCode({ code, label = "Example request" }: { code: string; label?: string }) {
  const [message, setMessage] = useState("");
  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setMessage("Copied");
    } catch {
      setMessage("Select the code to copy it.");
    }
  }
  return <div className="acq-code">
    <div className="acq-code-heading"><strong>{label}</strong><button type="button" className="button button-outline" onClick={copy}>Copy code</button></div>
    <pre tabIndex={0} aria-label={label}><code>{code}</code></pre>
    <span role="status" className="acq-copy-status">{message}</span>
  </div>;
}
