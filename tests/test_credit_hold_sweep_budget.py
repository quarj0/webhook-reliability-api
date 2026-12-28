from unittest.mock import Mock, patch

import psycopg

from apps.billing import credit_hold_sweep as sweep


def run_sweep(*, expired, funded, elapsed=None, failure=None):
    target = Mock()
    target.execute.return_value.fetchone.return_value = (True,)
    seen = []

    def ids(_, *, expired: bool):
        return next(expired_batches) if expired else funded

    def process_one(_, hold_id):
        seen.append(hold_id)
        if failure == hold_id:
            raise psycopg.errors.LockNotAvailable("fixture blocked hold")

    expired_batches = iter(expired)
    with (
        patch.object(sweep, "BATCH", 2),
        patch.object(sweep, "_sweep_ids", side_effect=ids),
        patch.object(sweep, "_process_one", side_effect=process_one),
        patch.object(sweep, "_transfer_notices") as transfer,
        patch.object(sweep, "_cleanup") as cleanup,
        patch.object(sweep, "notification_ready", return_value=True),
        patch.object(sweep, "monotonic", side_effect=elapsed, return_value=0.0),
    ):
        ready = sweep.run_credit_hold_sweep(target, "fixture-target")
    transfer.assert_called_once_with(target, "fixture-target")
    cleanup.assert_called_once_with(target)
    assert target.execute.call_args_list[0].args[1] == (ready,)
    return ready, seen


def test_full_expiry_batches_only_get_bounded_extra_work_and_never_delay_funding():
    assert run_sweep(expired=[[1, 2], [3, 4], [5, 6]], funded=[10, 11]) == (
        True,
        [1, 2, 10, 11, 3, 4, 5, 6],
    )


def test_extra_work_stops_mid_round_at_budget_but_transfers_notices():
    # Start; before scanning extra batch; before first row; before second row.
    assert run_sweep(expired=[[1, 2], [3, 4]], funded=[10], elapsed=[0.0, 1.0, 2.0, 21.0]) == (
        True,
        [1, 2, 10, 3],
    )


def test_known_failure_fences_admission_but_still_runs_funding_and_notice_paths():
    assert run_sweep(expired=[[1, 2]], funded=[10], failure=1) == (False, [1, 2, 10])
