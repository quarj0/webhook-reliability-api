-- Standalone rehearsal prerequisite. Not invoked by schema initialization.
-- Prevent older config publishers from modifying a dormant paid project.
ALTER TABLE hookstride_data.projects
    ADD COLUMN paid_pending_allocation_id uuid,
    ADD COLUMN paid_pending_allocation_epoch bigint,
    ADD CONSTRAINT projects_paid_pending_inert CHECK (
        (paid_pending_allocation_id IS NULL AND paid_pending_allocation_epoch IS NULL)
        OR (
            paid_pending_allocation_id IS NOT NULL
            AND paid_pending_allocation_epoch IS NOT NULL AND paid_pending_allocation_epoch > 0
            AND NOT active AND monthly_limit IS NOT NULL AND monthly_limit = 0
            AND config_generation = 0
            AND config_expires_at IS NOT NULL AND isfinite(config_expires_at)
        )
    );
