from unittest.mock import MagicMock, patch
from uuid import UUID

import pytest
from django.core.management.base import CommandError

from apps.billing.go_escrow import GoEscrowConflict
from apps.controlplane.management.commands.commission_go_fleet import (
    PRODUCTION_ROLES,
    Command,
    _require_production_refresh,
)

TARGET = UUID("11111111-1111-1111-1111-111111111111")
MODULE = "apps.controlplane.management.commands.commission_go_fleet"
KEY = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="


@pytest.fixture
def preflight(monkeypatch):
    for key, value in {
        "HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL": "postgresql://fixture@localhost/fixture",
        "HOOKSTRIDE_GO_FLEET_WORKER_LOGIN": "worker",
        "HOOKSTRIDE_GO_FLEET_LEGACY_LOGIN": "legacy",
        "HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN": "publisher",
        "HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY": KEY,
        "HOOKSTRIDE_GO_INBOUND_CONFIG_KEY": KEY,
    }.items():
        monkeypatch.setenv(key, value)

    with (
        patch(f"{MODULE}.psycopg.connect") as connect,
        patch(f"{MODULE}._target_identity", return_value=TARGET) as identity,
        patch(f"{MODULE}._require_guards") as guards,
        patch(f"{MODULE}.commission_workspace") as commission,
        patch(f"{MODULE}.Account") as account,
    ):
        target = connect.return_value.__enter__.return_value
        cursor = target.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (True,)
        yield identity, guards, commission, account, cursor


def test_read_only_preflight_does_not_scan_or_mutate_workspaces(preflight):
    identity, guards, commission, account, cursor = preflight
    Command().handle(check=True, apply=False, expected_target_id=TARGET)
    identity.assert_called_once()
    guards.assert_called_once_with(cursor, "worker")
    account.objects.filter.assert_not_called()
    commission.assert_not_called()


def test_apply_rejects_wrong_target_even_without_workspaces(preflight):
    identity, guards, commission, account, _ = preflight
    identity.return_value = UUID("22222222-2222-2222-2222-222222222222")
    with pytest.raises(CommandError, match="target identity"):
        Command().handle(check=False, apply=True, expected_target_id=TARGET)
    guards.assert_not_called()
    account.objects.filter.assert_not_called()
    commission.assert_not_called()


def test_apply_rejects_unprivileged_role_check_failure(preflight):
    _, guards, commission, account, cursor = preflight
    cursor.fetchone.return_value = (False,)
    with pytest.raises(CommandError, match="existing, distinct unprivileged PostgreSQL roles"):
        Command().handle(check=False, apply=True, expected_target_id=TARGET)
    guards.assert_not_called()
    account.objects.filter.assert_not_called()
    commission.assert_not_called()



def test_refresh_only_propagates_guarded_mode(preflight):
    _, _, commission, account, _ = preflight
    workspace = UUID("22222222-2222-2222-2222-222222222222")
    accounts = account.objects.filter.return_value.order_by.return_value
    accounts.values_list.return_value.distinct.return_value.iterator.return_value = [workspace]
    commission.return_value = "uncommissioned"
    Command().handle(check=False, apply=False, refresh_only=True, expected_target_id=TARGET)
    assert commission.call_args.kwargs["workspace_id"] == workspace
    assert commission.call_args.kwargs["refresh_only"] is True


def test_refresh_only_does_not_reserve_or_freeze_uncommissioned_workspace():
    from apps.controlplane.go_fleet_commission import commission_workspace

    module = "apps.controlplane.go_fleet_commission"
    workspace = UUID("22222222-2222-2222-2222-222222222222")
    project = UUID("33333333-3333-3333-3333-333333333333")
    target = MagicMock()
    cursor = target.cursor.return_value.__enter__.return_value
    for rows in ([], [(project, False, None)]):
        cursor.fetchall.return_value = rows
        with (
            patch(f"{module}._target_identity", return_value=TARGET),
            patch(f"{module}._active_scope", return_value=[project]),
            patch(f"{module}._lock_target_workspace"),
            patch(f"{module}._require_guards"),
            patch(f"{module}.prepare_paid_workspace") as reserve,
            patch(f"{module}.freeze_workspace_admission") as freeze,
            patch(f"{module}._publish") as publish,
            patch(f"{module}.renew_workspace_allowance") as renew,
        ):
            assert commission_workspace(
                target, workspace_id=workspace, expected_target_id=TARGET,
                worker_login="worker", legacy_login="legacy", publisher_login="publisher",
                delivery_key=bytes(32), inbound_key=bytes(32), refresh_only=True,
            ) == "uncommissioned"
            reserve.assert_not_called()
            freeze.assert_not_called()
            publish.assert_not_called()
            renew.assert_not_called()


def test_refresh_only_rejects_partial_ownership():
    from apps.controlplane.go_fleet_commission import commission_workspace

    module = "apps.controlplane.go_fleet_commission"
    workspace = UUID("22222222-2222-2222-2222-222222222222")
    first = UUID("33333333-3333-3333-3333-333333333333")
    second = UUID("44444444-4444-4444-4444-444444444444")
    target = MagicMock()
    target.cursor.return_value.__enter__.return_value.fetchall.return_value = [
        (first, True, TARGET), (second, False, None),
    ]
    with (
        patch(f"{module}._target_identity", return_value=TARGET),
        patch(f"{module}._active_scope", return_value=[first, second]),
        patch(f"{module}._lock_target_workspace"),
        patch(f"{module}._require_guards"),
        patch(f"{module}.prepare_paid_workspace") as reserve,
        patch(f"{module}._publish") as publish,
        pytest.raises(GoEscrowConflict, match="explicit reconciliation"),
    ):
        commission_workspace(
            target, workspace_id=workspace, expected_target_id=TARGET,
            worker_login="worker", legacy_login="legacy", publisher_login="publisher",
            delivery_key=bytes(32), inbound_key=bytes(32), refresh_only=True,
        )
    reserve.assert_not_called()
    publish.assert_not_called()


def test_production_refresh_propagates_refresh_only_after_binding(preflight):
    _, _, commission, account, _ = preflight
    accounts = account.objects.filter.return_value.order_by.return_value
    accounts.values_list.return_value.distinct.return_value.iterator.return_value = [TARGET]
    commission.return_value = "refreshed"
    with patch(f"{MODULE}._require_production_refresh") as binding:
        Command().handle(production_refresh=True, expected_target_id=TARGET)
    binding.assert_called_once()
    assert commission.call_args.kwargs["refresh_only"] is True


def test_production_refresh_refuses_before_workspace_scan(preflight):
    _, guards, commission, account, _ = preflight
    with (
        patch(f"{MODULE}._require_production_refresh",
              side_effect=GoEscrowConflict("Production control database binding does not match.")),
        pytest.raises(CommandError, match="binding does not match"),
    ):
        Command().handle(production_refresh=True, expected_target_id=TARGET)
    guards.assert_not_called()
    account.objects.filter.assert_not_called()
    commission.assert_not_called()


def test_production_refresh_checks_both_tls_sessions_and_database_pin():
    source, target = MagicMock(), MagicMock()
    for conn in (source, target):
        conn.pgconn.ssl_in_use = True
        conn.info.get_parameters.return_value = {"sslmode": "verify-full"}
        conn.info.host = "fixture-db"
        conn.info.dbname = "fixture"
    with patch(f"{MODULE}.connection") as django:
        django.vendor = "postgresql"
        django.connection = source
        cursor = django.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(TARGET,), None]
        _require_production_refresh(target, TARGET, PRODUCTION_ROLES)
        for conn in (source, target):
            conn.pgconn.ssl_in_use = False
            with pytest.raises(GoEscrowConflict, match="binding|TLS"):
                _require_production_refresh(target, TARGET, PRODUCTION_ROLES)
            conn.pgconn.ssl_in_use = True
        source.info.dbname = "other"
        with pytest.raises(GoEscrowConflict, match="binding"):
            _require_production_refresh(target, TARGET, PRODUCTION_ROLES)
        source.info.dbname = "fixture"
        cursor.fetchone.side_effect = [(UUID("22222222-2222-2222-2222-222222222222"),)]
        with pytest.raises(GoEscrowConflict, match="identity"):
            _require_production_refresh(target, TARGET, PRODUCTION_ROLES)
        with pytest.raises(GoEscrowConflict, match="roles"):
            _require_production_refresh(target, TARGET, {})


def test_concurrent_production_refresh_does_not_scan_workspaces(preflight):
    _, _, commission, account, cursor = preflight
    cursor.fetchone.side_effect = [(True,), (False,)]
    with patch(f"{MODULE}._require_production_refresh"):
        Command().handle(production_refresh=True, expected_target_id=TARGET)
    account.objects.filter.assert_not_called()
    commission.assert_not_called()
