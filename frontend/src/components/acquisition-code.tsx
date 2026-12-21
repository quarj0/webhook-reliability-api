"use client";
import { CopyIconButton } from "@/components/copy-icon-button";
export function AcquisitionCode({
  code,
  label = "Example request",
}: {
  code: string;
  label?: string;
}) {
  return (
    <div className="acq-code">
      <div className="acq-code-heading">
        <strong>{label}</strong>
        <CopyIconButton value={code} label="Copy code" />
      </div>
      <pre tabIndex={0} aria-label={label}>
        <code>{code}</code>
      </pre>
    </div>
  );
}
