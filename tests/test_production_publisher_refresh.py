from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID

import pytest

from apps.billing.go_escrow import GoEscrowConflict
from apps.controlplane.go_production_refresh import (
    read_commissioned_binding,
    refresh_commissioned_workspace,
)

MODULE = "apps.controlplane.go_production_refresh"
WORKSPACE = UUID("10000000-0000-4000-8000-000000000001")
ALLOCATION = UUID("30000000-0000-4000-8000-000000000001")
RENEWED = UUID("30000000-0000-4000-8000-000000000002")
TARGET = UUID("40000000-0000-4000-8000-000000000001")
FOREIGN = UUID("40000000-0000-4000-8000-000000000002")
STAGE = UUID("70000000-0000-4000-8000-000000000001")
NOW = datetime(2026, 12, 20, tzinfo=UTC)


def grant(**kwargs):
    return SimpleNamespace(**{
        "pk": ALLOCATION, "workspace_id": WORKSPACE, "target_id": TARGET,
        "project_ids": ["11000000-0000-4000-8000-000000000001"],
        "month": NOW.date().replace(day=1), "expires_at": NOW + timedelta(days=1),
        "source": "free", "consumed": None, "refund_seal_requested_at": None,
        **kwargs,
    })


@pytest.fixture
def binding_fixture():
    target = MagicMock()
    cursor = target.cursor.return_value.__enter__.return_value
    with (
        patch(f"{MODULE}.connection") as connection,
        patch(f"{MODULE}._target_identity", return_value=TARGET) as identity,
    ):
        connection.in_atomic_block = False
        yield target, cursor, connection, identity


@pytest.mark.parametrize("row,expected", (
    ((ALLOCATION, ALLOCATION), (ALLOCATION, ALLOCATION)),
    ((None, None), None),
))
def test_binding_uses_only_verified_read_only_operation(binding_fixture, row, expected):
    target, cursor, _, _ = binding_fixture
    cursor.fetchone.side_effect = [row, None]
    assert read_commissioned_binding(
        target, workspace_id=WORKSPACE, expected_target_id=TARGET,
    ) == expected
    assert cursor.execute.call_args_list[0].args == (
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
    )
    sql, params = cursor.execute.call_args.args
    assert "commissioned_workspace_binding" in sql
    assert params == (WORKSPACE, TARGET)


@pytest.mark.parametrize("row", (None, (None, ALLOCATION), (UUID(int=0), ALLOCATION)))
def test_binding_refuses_incomplete_proof(binding_fixture, row):
    target, cursor, _, _ = binding_fixture
    cursor.fetchone.side_effect = [row, None]
    with pytest.raises(GoEscrowConflict):
        read_commissioned_binding(
            target, workspace_id=WORKSPACE, expected_target_id=TARGET,
        )


@pytest.fixture
def sweep():
    target = MagicMock()
    allocation = grant()
    with (
        patch(f"{MODULE}.timezone.now", return_value=NOW),
        patch(f"{MODULE}.read_commissioned_binding", return_value=(ALLOCATION, ALLOCATION)) as bind,
        patch(f"{MODULE}.activate_initial_free", return_value=False) as activate,
        patch(f"{MODULE}._read_allocation", return_value=allocation) as read,
        patch(f"{MODULE}.active_paid_subscriptions") as paid,
        patch(f"{MODULE}.reserve_remaining_paid") as reserve_paid,
        patch(f"{MODULE}.reserve_remaining_free") as reserve_free,
        patch(f"{MODULE}.reserve_commissioned_flex_extension") as extend,
        patch(f"{MODULE}.stage_commissioned_configuration", return_value=STAGE) as stage,
        patch(f"{MODULE}.publish_staged_configuration") as publish,
        patch(f"{MODULE}._record_publication") as record,
        patch(f"{MODULE}.reconcile_commissioned_usage") as reconcile,
    ):
        extend.return_value = allocation
        paid.return_value.exists.return_value = False
        calls = MagicMock()
        for name, fn in (
            ("read", read), ("extend", extend), ("reserve_paid", reserve_paid),
            ("reserve_free", reserve_free), ("stage", stage),
            ("publish", publish), ("reconcile", reconcile),
        ):
            calls.attach_mock(fn, name)
        yield SimpleNamespace(
            target=target, allocation=allocation, bind=bind, paid=paid, calls=calls,
            activate=activate,
            reserve_paid=reserve_paid, reserve_free=reserve_free, extend=extend,
            stage=stage, publish=publish, reconcile=reconcile, record=record,
        )


def refresh(fixture):
    return refresh_commissioned_workspace(
        fixture.target, workspace_id=WORKSPACE, expected_target_id=TARGET,
        delivery_key=b"d" * 32, inbound_key=b"i" * 32,
    )


def test_uncommissioned_ineligible_never_reserves_or_writes(sweep):
    sweep.bind.return_value = None
    assert refresh(sweep) == "uncommissioned"
    assert not sweep.calls.mock_calls
    sweep.activate.assert_called_once_with(sweep.target,workspace_id=WORKSPACE,expected_target_id=TARGET)


def test_initial_free_runs_existing_verified_configuration_and_usage(sweep):
    sweep.bind.side_effect=[None,(ALLOCATION,ALLOCATION)]
    sweep.activate.return_value=True
    assert refresh(sweep)=="activated"
    assert [call[0] for call in sweep.calls.mock_calls]==["read","stage","publish","reconcile"]
    sweep.reserve_free.assert_not_called()


def test_initial_free_without_verified_binding_does_not_publish(sweep):
    sweep.bind.return_value=None
    sweep.activate.return_value=True
    with pytest.raises(GoEscrowConflict,match="verified binding"):
        refresh(sweep)
    sweep.stage.assert_not_called()


@pytest.mark.parametrize("source", ("free", "team", "flex"))
def test_current_refresh_publishes_before_usage_snapshot(sweep, source):
    sweep.allocation.source = source
    assert refresh(sweep) == "refreshed"
    names = [call[0] for call in sweep.calls.mock_calls]
    assert names == [
        "read", *(["extend"] if source == "flex" else []), "stage", "publish", "reconcile",
    ]
    sweep.record.assert_called_once_with(WORKSPACE, sweep.allocation.project_ids, ALLOCATION, NOW)
    assert sweep.publish.call_args.kwargs["stage_id"] == STAGE
    assert sweep.publish.call_args.kwargs["allocation_id"] == ALLOCATION
    assert sweep.reconcile.call_args.kwargs["handoff_epoch"] == ALLOCATION


@pytest.mark.parametrize("paid", (False, True))
def test_expired_month_settles_before_new_reservation(sweep, paid):
    sweep.allocation.month = (NOW.date().replace(day=1) - timedelta(days=1)).replace(day=1)
    sweep.allocation.expires_at = NOW - timedelta(days=1)
    settled = grant(
        month=sweep.allocation.month, expires_at=sweep.allocation.expires_at, consumed=2,
    )
    sweep.reconcile.return_value = settled
    sweep.paid.return_value.exists.return_value = paid
    reserve = sweep.reserve_paid if paid else sweep.reserve_free
    reserve.return_value = grant(pk=RENEWED)
    assert refresh(sweep) == "refreshed"
    assert [call[0] for call in sweep.calls.mock_calls] == [
        "read", "reconcile", "reserve_paid" if paid else "reserve_free",
        "stage", "publish", "reconcile",
    ]
    assert sweep.reconcile.call_args_list[0].kwargs["seal_expired"] is True
    assert reserve.call_args.kwargs["commissioned_binding"] == (ALLOCATION, ALLOCATION)
    assert sweep.publish.call_args.kwargs["allocation_id"] == RENEWED
    assert sweep.reconcile.call_args.kwargs["allocation_id"] == RENEWED


def test_retry_after_settled_expiry_reserves_idempotently(sweep):
    sweep.allocation.month = (NOW.date().replace(day=1) - timedelta(days=1)).replace(day=1)
    sweep.allocation.expires_at = NOW - timedelta(days=1)
    sweep.allocation.consumed = 2
    sweep.reserve_free.return_value = grant(pk=RENEWED)
    assert refresh(sweep) == "refreshed"
    assert sweep.reconcile.call_count == 1
    assert sweep.reconcile.call_args.kwargs["allocation_id"] == RENEWED


@pytest.mark.parametrize("change", (
    {"target_id": FOREIGN}, {"workspace_id": FOREIGN}, {"consumed": 2},
    {"refund_seal_requested_at": NOW},
))
def test_mismatched_or_sealed_source_never_publishes(sweep, change):
    for name, value in change.items():
        setattr(sweep.allocation, name, value)
    with pytest.raises(GoEscrowConflict):
        refresh(sweep)
    sweep.extend.assert_not_called()
    sweep.stage.assert_not_called()
    sweep.publish.assert_not_called()


def test_same_month_expiry_settles_without_resetting_quota(sweep):
    sweep.allocation.expires_at = NOW - timedelta(seconds=1)
    sweep.reconcile.return_value = grant(expires_at=sweep.allocation.expires_at, consumed=2)
    with pytest.raises(GoEscrowConflict, match="same-month"):
        refresh(sweep)
    sweep.reconcile.assert_called_once()
    sweep.reserve_free.assert_not_called()
    sweep.reserve_paid.assert_not_called()
    sweep.stage.assert_not_called()


def test_publication_failure_does_not_observe_or_settle_new_usage(sweep):
    sweep.publish.side_effect = GoEscrowConflict("configuration changed")
    with pytest.raises(GoEscrowConflict, match="configuration changed"):
        refresh(sweep)
    sweep.reconcile.assert_not_called()
    sweep.record.assert_not_called()
