from unittest.mock import patch
from uuid import UUID

import psycopg
import pytest
from django.core.management.base import CommandError
from django.db import connection

from apps.controlplane.management.commands.commission_go_fleet import Command
from apps.webhooks.models import Account, Project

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

        def execute(query, *_args, **_kwargs):
            if "THEN 'legacy' ELSE 'versioned'" in query:
                cursor.fetchone.return_value = ("legacy",)

        cursor.execute.side_effect = execute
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


@pytest.mark.parametrize("dsn", [
    "postgresql://hookstride_go_fleet_publisher:fixture@example.invalid/hookstride_go_staging?sslmode=require",
    "postgresql://owner:fixture@127.0.0.1/hookstride_go_staging?sslmode=disable",
    "postgresql://hookstride_go_fleet_publisher:fixture@127.0.0.1/production?sslmode=disable",
])
def test_polling_rejects_unpinned_publisher_before_workspace_scan(preflight, monkeypatch, dsn):
    identity, guards, commission, account, cursor = preflight
    monkeypatch.setenv("HOOKSTRIDE_GO_STAGING_POLLING_PUBLISHER_DSN", dsn)
    monkeypatch.setenv("HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN", "hookstride_go_fleet_publisher")
    with pytest.raises(CommandError, match="pinned, separate staging publisher"):
        Command().handle(check=True, apply=False, expected_target_id=TARGET)
    identity.assert_not_called()
    guards.assert_not_called()
    account.objects.filter.assert_not_called()
    commission.assert_not_called()


@pytest.mark.django_db(transaction=True)
def test_apply_materializes_bounded_scope_without_server_side_cursor(preflight, monkeypatch):
    _, _, commission, _, _ = preflight
    # Exercise the actual ORM discovery with a tiny page bound, including a
    # duplicate project, inactive workspace and inactive-only workspace.
    monkeypatch.setattr(f"{MODULE}.WORKSPACE_BATCH_SIZE", 2)
    accounts = [
        Account.objects.create(name=f"Fixture {i}", slug=f"fleet-{i}", is_active=i != 4)
        for i in range(6)
    ]
    for index, account in enumerate(accounts[:5]):
        Project.objects.create(
            account=account, name="Production", slug="prod", is_active=index != 3,
        )
    Project.objects.create(account=accounts[0], name="Second production", slug="second")

    seen = []

    def transfer(_target, *, workspace_id, **_kwargs):
        seen.append(workspace_id)
        # Transaction pooling may return us to a different physical session
        # between workspace commits. No named server cursor may survive that.
        if connection.vendor == "postgresql":
            connection.close()
        return "refreshed"

    commission.side_effect = transfer
    with (
        patch(f"{MODULE}.Account", Account),
        patch.object(connection, "chunked_cursor", side_effect=AssertionError("named cursor")),
    ):
        Command().handle(check=False, apply=True, expected_target_id=TARGET)
    assert seen == sorted(account.pk for account in accounts[:3])
