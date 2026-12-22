-- Regular DDL is for an empty bootstrap fixture. The reviewed live dev
-- renderer substitutes CONCURRENTLY only outside a transaction.
CREATE INDEX IF NOT EXISTS workspace_intake_projects_workspace_order_idx
    ON hookstride_data.workspace_intake_projects(workspace_id, project_id);
-- Exact complementary predicates used by the claim path; avoid scanning
-- an outage backlog merely to find the other lane.
CREATE INDEX IF NOT EXISTS delivery_outbox_fresh_lane_idx
    ON hookstride_data.delivery_outbox(scope_project,scope_destination,available_at,event_id)
    WHERE completed_attempts=0 AND lease_token IS NULL AND auto_replay_policy IS NULL;
CREATE INDEX IF NOT EXISTS delivery_outbox_recovery_lane_idx
    ON hookstride_data.delivery_outbox(scope_project,scope_destination,available_at,event_id)
    WHERE completed_attempts<>0 OR lease_token IS NOT NULL OR auto_replay_policy IS NOT NULL;
