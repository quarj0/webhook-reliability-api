from unittest.mock import MagicMock, patch
from uuid import UUID

import psycopg
import pytest
from django.core.management.base import CommandError
from django.db import connection

from apps.billing.go_escrow import GoEscrowConflict
from apps.controlplane.go_fleet_commission import _require_owned_workspace_scope
from apps.controlplane.management.commands.commission_go_fleet import (
    PRODUCTION_ROLES,
    Command,
    _require_production_refresh,
)
from apps.webhooks.models import Account, Project

TARGET = UUID("11111111-1111-1111-1111-111111111111")
MODULE = "apps.controlplane.management.commands.commission_go_fleet"
KEY = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="


@pytest.fixture
def preflight(monkeypatch):
    monkeypatch.delenv("HOOKSTRIDE_WORKER_ISOLATION", raising=False)
    monkeypatch.delenv("HOOKSTRIDE_GO_PUBLISHER_DATABASE_PASSWORD", raising=False)
    for key, value in {
        "HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL": "postgresql://fixture@localhost/fixture",
        "HOOKSTRIDE_GO_PUBLISHER_DATABASE_URL": "postgresql://publisher@localhost/fixture",
        "HOOKSTRIDE_GO_FLEET_WORKER_LOGIN": "worker",
        "HOOKSTRIDE_GO_FLEET_LEGACY_LOGIN": "legacy",
        "HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN": "publisher",
        "HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY": KEY,
        "HOOKSTRIDE_GO_INBOUND_CONFIG_KEY": KEY,
    }.items():
        monkeypatch.setenv(key, value)

    with (
        patch(f"{MODULE}.psycopg") as target_driver,
        patch(f"{MODULE}._target_identity", return_value=TARGET) as identity,
        patch(f"{MODULE}._require_guards") as guards,
        patch(f"{MODULE}.commission_workspace") as commission,
        patch(f"{MODULE}.Account") as account,
    ):
        target_driver.Error = psycopg.Error
        target = target_driver.connect.return_value.__enter__.return_value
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
    _, _, commission, _, _ = preflight
    workspace = UUID("22222222-2222-2222-2222-222222222222")
    commission.return_value = "uncommissioned"
    with patch(f"{MODULE}.active_workspace_ids", return_value=[workspace]):
        Command().handle(check=False, apply=False, refresh_only=True, expected_target_id=TARGET)
    assert commission.call_args.kwargs["workspace_id"] == workspace
    assert commission.call_args.kwargs["refresh_only"] is True


@patch(
    "apps.controlplane.go_versioned_project_commission.has_versioned_workspace_history",
    new=lambda *_: False,
)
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


@patch(
    "apps.controlplane.go_versioned_project_commission.has_versioned_workspace_history",
    new=lambda *_: False,
)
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


def test_production_refresh_uses_restricted_binding_instead_of_commissioning(preflight):
    _, guards, commission, _, _ = preflight
    with (
        patch(f"{MODULE}.active_workspace_ids", return_value=[TARGET]),
        patch(f"{MODULE}._require_production_refresh") as binding,
        patch(f"{MODULE}.refresh_commissioned_workspace", return_value="refreshed") as refresh,
    ):
        Command().handle(production_refresh=True, expected_target_id=TARGET)
    binding.assert_called_once()
    assert refresh.call_args.kwargs["workspace_id"] == TARGET
    assert refresh.call_args.kwargs["expected_target_id"] == TARGET
    commission.assert_not_called()
    guards.assert_not_called()


def test_production_refresh_has_no_schema_owner_dsn_fallback(preflight, monkeypatch):
    identity, guards, commission, account, _ = preflight
    monkeypatch.delenv("HOOKSTRIDE_GO_PUBLISHER_DATABASE_URL")
    with pytest.raises(CommandError, match="Configure the pinned target"):
        Command().handle(production_refresh=True, expected_target_id=TARGET)
    identity.assert_not_called()
    guards.assert_not_called()
    account.objects.filter.assert_not_called()
    commission.assert_not_called()


def test_production_refresh_uses_existing_isolated_gateway(preflight, monkeypatch):
    from apps.controlplane.management.commands import commission_go_fleet

    monkeypatch.setenv("HOOKSTRIDE_WORKER_ISOLATION", "production")
    monkeypatch.setenv("POSTGRES_CONNECT_HOSTADDR", "10.240.242.4")
    monkeypatch.setenv("POSTGRES_CONNECT_PORT", "5432")
    with patch(f"{MODULE}._require_production_refresh"):
        Command().handle(production_refresh=True, expected_target_id=TARGET)
    commission_go_fleet.psycopg.connect.assert_called_once_with(
        "postgresql://publisher@localhost/fixture", autocommit=True, connect_timeout=5,
        hostaddr="10.240.242.4", port=5432,
    )


def test_production_refresh_refuses_missing_isolated_gateway(preflight, monkeypatch):
    identity, _, commission, account, _ = preflight
    monkeypatch.setenv("HOOKSTRIDE_WORKER_ISOLATION", "production")
    monkeypatch.setenv("POSTGRES_CONNECT_HOSTADDR", "127.0.0.1")
    monkeypatch.setenv("POSTGRES_CONNECT_PORT", "5432")
    with pytest.raises(CommandError, match="isolated database gateway"):
        Command().handle(production_refresh=True, expected_target_id=TARGET)
    identity.assert_not_called()
    commission.assert_not_called()
    account.objects.filter.assert_not_called()


def test_production_refresh_refuses_unverified_role(preflight):
    _, guards, commission, account, cursor = preflight
    cursor.fetchone.return_value = (False,)
    with (
        patch(f"{MODULE}._require_production_refresh"),
        pytest.raises(CommandError, match="Restricted production publisher proof failed"),
    ):
        Command().handle(production_refresh=True, expected_target_id=TARGET)
    account.objects.filter.assert_not_called()
    commission.assert_not_called()
    guards.assert_not_called()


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
        conn.info.port = 5432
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
        source.info.host = "other-db"
        with pytest.raises(GoEscrowConflict, match="binding"):
            _require_production_refresh(target, TARGET, PRODUCTION_ROLES)
        source.info.host = "fixture-db"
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


@pytest.mark.parametrize("mismatch", (
    "foreign_workspace", "missing_project", "extra_project", "stale_epoch",
    "wrong_worker", "wrong_publisher", "wrong_generation", "wrong_grant_scope",
))
def test_refresh_scope_rejects_identity_without_exact_resource_scope(mismatch):
    workspace = UUID("22222222-2222-2222-2222-222222222222")
    project = UUID("33333333-3333-3333-3333-333333333333")
    extra = UUID("44444444-4444-4444-4444-444444444444")
    row = (project, workspace, TARGET, 1, True, True, True)
    rows = [row]
    if mismatch == "foreign_workspace":
        rows = [(project, extra, *row[2:])]
    elif mismatch == "missing_project":
        rows = []
    elif mismatch == "extra_project":
        rows.append((extra, *row[1:]))
    elif mismatch == "stale_epoch":
        rows = [(*row[:2], extra, *row[3:])]
    elif mismatch == "wrong_worker":
        rows = [(*row[:4], False, True, True)]
    elif mismatch == "wrong_publisher":
        rows = [(*row[:5], False, True)]
    elif mismatch == "wrong_generation":
        rows = [(*row[:3], 2, *row[4:])]
    elif mismatch == "wrong_grant_scope":
        rows = [(*row[:-1], False)]
    cursor = MagicMock()
    cursor.fetchall.return_value = rows
    with pytest.raises(GoEscrowConflict, match="workspace scope or delivery publisher"):
        _require_owned_workspace_scope(
            cursor, workspace, [project], TARGET, "worker", "publisher",
        )


def test_refresh_scope_accepts_only_the_complete_bound_workspace():
    workspace = UUID("22222222-2222-2222-2222-222222222222")
    scope = [UUID("33333333-3333-3333-3333-333333333333"),
             UUID("44444444-4444-4444-4444-444444444444")]
    cursor = MagicMock()
    cursor.fetchall.return_value = [
        (project, workspace, TARGET, 1, True, True, True) for project in scope
    ]
    _require_owned_workspace_scope(cursor, workspace, scope, TARGET, "worker", "publisher")
    query, params = cursor.execute.call_args.args
    assert "FOR UPDATE OF p, b" in query
    assert params == ("worker", "publisher", scope, workspace)


@patch(
    "apps.controlplane.go_versioned_project_commission.has_versioned_workspace_history",
    new=lambda *_: False,
)
def test_scope_failure_precedes_all_quota_and_configuration_writes():
    from apps.controlplane.go_fleet_commission import commission_workspace

    module = "apps.controlplane.go_fleet_commission"
    workspace = UUID("22222222-2222-2222-2222-222222222222")
    project = UUID("33333333-3333-3333-3333-333333333333")
    target = MagicMock()
    cursor = target.cursor.return_value.__enter__.return_value
    cursor.fetchall.side_effect = [
        [(project, True, TARGET)],
        [(project, UUID("44444444-4444-4444-4444-444444444444"), TARGET, 1, True, True, True)],
    ]
    with (
        patch(f"{module}._target_identity", return_value=TARGET),
        patch(f"{module}._active_scope", return_value=[project]),
        patch(f"{module}._lock_target_workspace"),
        patch(f"{module}._require_guards"),
        patch(f"{module}.renew_workspace_allowance") as renew,
        patch(f"{module}.extend_flex_allowance") as extend,
        patch(f"{module}._publish") as publish,
        patch(f"{module}.prepare_paid_workspace") as prepare,
        pytest.raises(GoEscrowConflict, match="workspace scope or delivery publisher"),
    ):
        commission_workspace(
            target, workspace_id=workspace, expected_target_id=TARGET,
            worker_login="worker", legacy_login="legacy", publisher_login="publisher",
            delivery_key=bytes(32), inbound_key=bytes(32), refresh_only=True,
        )
    renew.assert_not_called()
    extend.assert_not_called()
    publish.assert_not_called()
    prepare.assert_not_called()

@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("mode", ("apply", "refresh_only", "production_refresh"))
def test_fleet_modes_materialize_bounded_scope_without_server_side_cursor(
    preflight, monkeypatch, mode,
):
    _, _, commission, _, _ = preflight
    # Actual ORM discovery over several pages; use the production-only source
    # scope and ensure duplicate projects do not duplicate a workspace refresh.
    monkeypatch.setattr(f"{MODULE}.WORKSPACE_BATCH_SIZE", 2)
    accounts = [
        Account.objects.create(name=f"Fixture {i}", slug=f"fleet-{i}", is_active=i != 4)
        for i in range(8)
    ]
    for index, account in enumerate(accounts[:7]):
        Project.objects.create(
            account=account, name="Production", slug="prod", is_active=index != 3,
        )
    Project.objects.create(account=accounts[0], name="Second production", slug="second")
    seen = []

    def transfer(_target, *, workspace_id, **_kwargs):
        seen.append(workspace_id)
        # Model a transaction-pool reassignment after each independent
        # workspace transaction; no server-side cursor may survive this.
        if connection.vendor == "postgresql":
            connection.close()
        return "refreshed"

    commission.side_effect = transfer
    with (
        patch(f"{MODULE}.Account", Account),
        patch(f"{MODULE}._require_production_refresh"),
        patch(f"{MODULE}.refresh_commissioned_workspace", side_effect=transfer) as refresh,
        patch.object(connection, "chunked_cursor", side_effect=AssertionError("named cursor")),
    ):
        Command().handle(**{mode: True}, expected_target_id=TARGET)
    assert seen == sorted(accounts[i].pk for i in (0, 1, 2, 5, 6))
    if mode == "production_refresh":
        commission.assert_not_called()
        assert refresh.call_count == 5
    else:
        refresh.assert_not_called()
        assert commission.call_count == 5
