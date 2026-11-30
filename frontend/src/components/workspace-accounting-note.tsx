import type { Usage } from "@/lib/types";
import { parseWorkspaceAllowance } from "@/lib/workspace-allowance";

export function WorkspaceAccountingNote({ allowance }: { allowance?: Usage["allowance"] }) {
  const state = parseWorkspaceAllowance(allowance);
  if (!state || state.workspace_events_accepted === undefined ||
      state.workspace_go_events_reconciled === undefined ||
      state.workspace_go_events_reserved === undefined) return null;
  const format = (value: number) => value.toLocaleString("en-US");
  return (
    <div className="workspace-muted text-sm mt-2" aria-label="Workspace accounting">
      <p>Recorded workspace acceptance this UTC month: {format(state.workspace_events_accepted)} events.
        This includes {format(state.workspace_go_events_reconciled)} reconciled events.</p>
      <p>{format(state.workspace_go_events_reserved)} event units reserved for outstanding processing allocations.
        Some may already have been used but not yet reconciled. Remaining balances already exclude reserved units;
        do not subtract them again. Recorded acceptance is not a live count of unreconciled activity.</p>
    </div>
  );
}
