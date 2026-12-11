"use client";
import { useEffect, useId, useRef, type ReactNode } from "react";

export function SettingsDialog({title, children, busy=false, onClose}:{title:string;children:ReactNode;busy?:boolean;onClose:()=>void}) {
  const ref=useRef<HTMLDialogElement>(null);
  const id=useId();
  useEffect(()=>{
    const dialog=ref.current;
    const previous=document.activeElement;
    if (dialog && !dialog.open) dialog.showModal();
    return ()=>{
      if (dialog?.open) dialog.close();
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
    };
  },[]);
  return <dialog ref={ref} className="hs-secret-dialog" aria-labelledby={id} onCancel={event=>{event.preventDefault();if(!busy)onClose();}}>
    <div className="hs-secret-dialog-content">
      <div className="workspace-card-head"><h2 id={id}>{title}</h2><button type="button" className="workspace-button workspace-button-alt" aria-label="Close dialog" disabled={busy} onClick={onClose}>×</button></div>
      {children}
    </div>
  </dialog>;
}
