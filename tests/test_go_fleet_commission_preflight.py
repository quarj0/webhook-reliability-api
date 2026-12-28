from io import StringIO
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


def test_missing_explicit_replay_authority_fail_closed(preflight, monkeypatch):
    from apps.controlplane.management.commands import commission_go_fleet

    identity, guards, commission, account, _ = preflight
    target = commission_go_fleet.psycopg.connect.return_value.__enter__.return_value
    target.info.dbname = "hookstride_go_staging"
    monkeypatch.setenv(
        "HOOKSTRIDE_GO_STAGING_REPLAY_PUBLISHER_DSN", "postgresql://fixture",
    )
    with (
        patch(f"{MODULE}.replay_publisher_ready", return_value=False),
        pytest.raises(CommandError, match="missing or incomplete"),
    ):
        Command().handle(check=True, apply=False, expected_target_id=TARGET)
    identity.assert_not_called()
    guards.assert_not_called()
    commission.assert_not_called()
    account.objects.filter.assert_not_called()


def test_missing_optional_replay_keeps_ordinary_core_preflight(preflight, monkeypatch):
    from apps.controlplane.management.commands import commission_go_fleet

    identity, guards, commission, account, _ = preflight
    target = commission_go_fleet.psycopg.connect.return_value.__enter__.return_value
    target.info.dbname = "hookstride_go_staging"
    target.info.user = "hookstride_go_fleet_publisher"
    target.execute.return_value.fetchone.return_value = (True,)
    monkeypatch.setenv(
        "HOOKSTRIDE_GO_STAGING_POLLING_PUBLISHER_DSN",
        "postgresql://hookstride_go_fleet_publisher:fixture@127.0.0.1/"
        "hookstride_go_staging?sslmode=disable",
    )
    monkeypatch.setenv("HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN", "hookstride_go_fleet_publisher")
    stderr = StringIO()
    with patch(f"{MODULE}.replay_publisher_ready", return_value=False) as replay:
        Command(stderr=stderr).handle(check=True, apply=False, expected_target_id=TARGET)
    replay.assert_called_once_with(target, TARGET)
    identity.assert_called_once()
    guards.assert_called_once()
    assert "ordinary delivery remains available" in stderr.getvalue()
    commission.assert_not_called()
    account.objects.filter.assert_not_called()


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


@pytest.mark.django_db
def test_apply_observes_usage_even_when_previous_workspace_observation_failed(preflight):
    _, _, commission, _, _ = preflight
    commission.return_value = "refreshed"
    workspaces = [UUID(int=1), UUID(int=2)]
    with (
        patch(f"{MODULE}.active_workspace_ids", return_value=workspaces),
        patch(f"{MODULE}.WorkspaceGoAllocation.objects.filter") as query,
        patch(f"{MODULE}.reconcile_open_usage", side_effect=[psycopg.Error(), None]) as observe,
    ):
        query.return_value.values_list.return_value.first.return_value = UUID(int=3)
        Command().handle(check=False, apply=True, expected_target_id=TARGET)
    assert commission.call_count == 2
    assert [call.kwargs["workspace_id"] for call in observe.call_args_list] == workspaces
    assert all(call.kwargs["allocation_id"] == UUID(int=3) for call in observe.call_args_list)
    assert all(call.kwargs["target_id"] == TARGET and call.kwargs["consumed__isnull"]
               for call in query.call_args_list)


@pytest.mark.django_db(transaction=True)
def test_refresh_reports_cumulative_go_sends_once():
    from datetime import timedelta

    from django.utils import timezone

    from apps.billing.go_escrow import _publish_open_usage
    from apps.billing.models import WorkspaceGoAllocation
    from apps.controlplane.management.commands.commission_go_fleet import refresh_usage
    from apps.webhooks.allowances import usage_snapshot

    workspace = Account.objects.create(name="Usage", slug="usage")
    project = Project.objects.create(account=workspace, name="Production", slug="prod")
    now = timezone.now()
    WorkspaceGoAllocation.objects.create(
        workspace=workspace, epoch=1, target_id=TARGET, month=now.date().replace(day=1),
        source="free", expires_at=now + timedelta(days=1), units=100,
        project_ids=[str(project.pk)],
    )
    before = usage_snapshot(project)["events_remaining"]
    with patch(f"{MODULE}.reconcile_open_usage") as observe:
        for count in (1, 1, 3):
            def publish(target, *, workspace_id, allocation_id, accepted=count):
                return _publish_open_usage(
                    workspace_id, allocation_id, accepted, {str(project.pk): accepted}, now,
                )

            observe.side_effect = publish
            refresh_usage(None, workspace.pk, TARGET)
            snapshot = usage_snapshot(project)
            assert snapshot["events_accepted"] == count
            assert snapshot["workspace_monthly_events"] == count
            assert snapshot["events_remaining"] == before - count
