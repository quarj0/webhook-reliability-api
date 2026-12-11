import { CopyIcon } from "@/components/copy-icon";

export function AcquisitionCode({ code, label = "Example request" }: { code: string; label?: string }) {
  return <div className="acq-code">
    <div className="acq-code-heading"><strong>{label}</strong><CopyIcon label="Copy code" value={code}/></div>
    <pre tabIndex={0} aria-label={label}><code>{code}</code></pre>
  </div>;
}
