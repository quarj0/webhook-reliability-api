"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import toast from "react-hot-toast";
import {SettingsDialog} from "@/components/settings-dialog";

export function DeleteProject({ id, name }: { id: string; name: string }) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();

  const [confirmation, setConfirmation] = useState("");
  const [open,setOpen]=useState(false);

  function remove() {
    if (pending || confirmation !== name) return;
    startTransition(async () => {
      try {
        const response = await fetch(`/api/projects/${id}`, {
          method: "DELETE",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ confirmation_name: confirmation }),
        });
        if (response.status === 401) {
          router.replace("/login");
          return;
        }
        if (!response.ok) {
          toast.error("Could not delete the project.");
          return;
        }
        toast.success("Project deleted.");
        router.replace("/dashboard");
        router.refresh();
      } catch {
        toast.error("Project service unavailable.");
      }
    });
  }

  return (
    <section
      className="workspace-card"
      aria-labelledby="delete-project-heading"
    >
      <div className="workspace-card-head">
        <div>
          <h2 id="delete-project-heading">Delete project</h2>
          <p>
            Deleting this project removes access to the project and disables its API
            keys and destinations. Delivery and billing records are retained.
          </p>
        </div>
      </div>
      <button type="button" className="workspace-button workspace-button-danger" onClick={()=>{setConfirmation("");setOpen(true);}}>Delete project</button>
      {open && <SettingsDialog title="Delete project" busy={pending} onClose={()=>setOpen(false)}>
        <p>This removes access to <strong>{name}</strong> and disables its API keys and destinations. Delivery and billing records are retained.</p>
        <form onSubmit={event=>{event.preventDefault();remove();}}>
          <label className="workspace-field" htmlFor={"delete-confirmation-"+id}>Type <strong>{name}</strong> to confirm deletion.
            <input id={"delete-confirmation-"+id} value={confirmation} onChange={event=>setConfirmation(event.target.value)} autoComplete="off" spellCheck={false} disabled={pending} autoFocus/>
          </label>
          <div className="workspace-actions">
            <button type="submit" className="workspace-button workspace-button-danger" disabled={pending||confirmation!==name}>{pending?"Deleting…":"Delete project"}</button>
            <button type="button" className="workspace-button workspace-button-alt" disabled={pending} onClick={()=>setOpen(false)}>Cancel</button>
          </div>
        </form>
      </SettingsDialog>}
    </section>
  );
}
