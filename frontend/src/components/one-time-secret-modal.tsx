"use client";

import { useEffect, useId, useRef } from "react";
import { CopyIcon } from "@/components/copy-icon";

export function OneTimeSecretModal({
  secret,
  title,
  description,
  copyLabel = "Copy secret",
  extraAction,
  onDone,
}: {
  secret: string;
  title: string;
  description: string;
  copyLabel?: string;
  extraAction?: { label: string; onClick: () => void } | { label: string; copyValue: string };
  onDone: () => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const completing = useRef(false);
  const headingId = useId();
  const descriptionId = useId();

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const previous = document.activeElement;
    if (!dialog.open) dialog.showModal();
    return () => {
      if (dialog.open) dialog.close();
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
    };
  }, []);

  return (
    <dialog
      ref={dialogRef}
      className="hs-secret-dialog"
      aria-labelledby={headingId}
      aria-describedby={descriptionId}
      onCancel={(event) => event.preventDefault()}
    >
      <div className="hs-secret-dialog-content">
        <p className="hs-secret-dialog-label">One-time credential</p>
        <h2 id={headingId}>{title}</h2>
        <p className="hs-secret-dialog-description" id={descriptionId}>
          {description}
        </p>
        <div className="hs-copy-row">
          <code className="hs-secret-dialog-value" tabIndex={0}>{secret}</code>
          <CopyIcon label={copyLabel} value={secret} autoFocus/>
        </div>
        <div className="hs-secret-dialog-actions">
          {extraAction && ("copyValue" in extraAction
            ? <CopyIcon label={extraAction.label} value={extraAction.copyValue}/>
            : <button type="button" onClick={extraAction.onClick}>{extraAction.label}</button>)}
          <button type="button" onClick={() => {
            if (completing.current) return;
            completing.current = true;
            onDone();
          }}>
            Done
          </button>
        </div>
      </div>
    </dialog>
  );
}
