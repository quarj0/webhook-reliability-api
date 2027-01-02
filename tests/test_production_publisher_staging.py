import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID

import pytest
from django.test import override_settings
from django.utils import timezone

from apps.billing.go_escrow import GoEscrowConflict
from apps.controlplane.go_production_config import (
    _project_payload,
    publish_staged_configuration,
    stage_commissioned_configuration,
)
from apps.controlplane.go_project_sync import IntakeConfiguration

MODULE = "apps.controlplane.go_production_config"
WORKSPACE = UUID("10000000-0000-4000-8000-000000000001")
PROJECT = UUID("20000000-0000-4000-8000-000000000001")
FOREIGN = UUID("20000000-0000-4000-8000-000000000002")
ALLOCATION = UUID("30000000-0000-4000-8000-000000000001")
TARGET = UUID("40000000-0000-4000-8000-000000000001")
DESTINATION = UUID("50000000-0000-4000-8000-000000000001")
SOURCE = UUID("60000000-0000-4000-8000-000000000001")
STAGE = UUID("70000000-0000-4000-8000-000000000001")


def fixture_config(**kwargs):
    return IntakeConfiguration(**{
        "keys": ((b"k" * 32, None),),
        "destinations": ((DESTINATION, "Receiver"),),
        "delivery": ((DESTINATION, b"d" * 40),),
        "delivery_replay_policies": {DESTINATION: b"r" * 32},
        "inbound": ((SOURCE, b"i" * 40),),
        **kwargs,
    })


@override_settings(GO_DASHBOARD_READ_TOKEN="")
def test_payload_contains_only_scope_and_ciphertext():
    assert _project_payload(PROJECT, fixture_config(), 30) == {
        "project_id": str(PROJECT), "retention_days": 30, "history_digest": None,
        "keys": [{"digest": (b"k" * 32).hex(), "expires_at": None}],
        "destinations": [{
            "id": str(DESTINATION), "name": "Receiver", "config": (b"d" * 40).hex(),
            "replay_policy": (b"r" * 32).hex(),
        }],
        "inbound": [{"id": str(SOURCE), "config": (b"i" * 40).hex()}],
    }


@pytest.mark.parametrize("change", (
    {"delivery": ((FOREIGN, b"d" * 40),)},
    {"delivery": ((DESTINATION, b"short"),)},
    {"delivery_replay_policies": {FOREIGN: b"r" * 32}},
    {"keys": ((b"k" * 32, None), (b"k" * 32, None))},
    {"inbound": ((SOURCE, b"i" * 40), (SOURCE, b"i" * 40))},
))
@override_settings(GO_DASHBOARD_READ_TOKEN="")
def test_payload_refuses_wrong_or_duplicate_resource_scope(change):
    with pytest.raises(GoEscrowConflict):
        _project_payload(PROJECT, fixture_config(**change), 30)


@pytest.mark.parametrize("change", (
    {"environment": "testing"}, {"key_scopes": {b"k" * 32: ["events:read"]}},
))
@override_settings(GO_DASHBOARD_READ_TOKEN="")
def test_legacy_contract_refuses_future_environment_and_scoped_credentials(change):
    config = SimpleNamespace(**{**vars(fixture_config()), **change})
    with pytest.raises(GoEscrowConflict, match="production and legacy key scope"):
        _project_payload(PROJECT, config, 30)


@pytest.fixture
def stage_fixture():
    now = timezone.now()
    allocation = SimpleNamespace(
        pk=ALLOCATION, workspace_id=WORKSPACE, target_id=TARGET,
        consumed=None, refund_seal_requested_at=None, month=now.date().replace(day=1),
        expires_at=now + timedelta(minutes=5), project_ids=[str(PROJECT)], source="flex",
    )
    with (
        patch(f"{MODULE}.connection") as connection,
        patch(f"{MODULE}.transaction.atomic") as atomic,
        patch(f"{MODULE}._active_scope", return_value=[PROJECT]),
        patch(f"{MODULE}._require_frozen_django_scope") as scope,
        patch(f"{MODULE}._read_allocation", return_value=allocation),
        patch(f"{MODULE}.allocation_plan_current", return_value=True),
        patch(f"{MODULE}._configuration", return_value=fixture_config()) as configuration,
    ):
        connection.vendor = "postgresql"
        cursor = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchone.side_effect = [(False,), (STAGE,), None]
        yield allocation, atomic, scope, configuration, cursor


def stage():
    return stage_commissioned_configuration(
        workspace_id=WORKSPACE, allocation_id=ALLOCATION, expected_target_id=TARGET,
        handoff_epoch=ALLOCATION, delivery_key=b"x" * 32, inbound_key=b"y" * 32,
    )


@override_settings(GO_DASHBOARD_READ_TOKEN="", WEBHOOK_EVENT_RETENTION_DAYS=30)
def test_stage_constructs_snapshot_inside_one_durable_source_transaction(stage_fixture):
    _, atomic, scope, configuration, cursor = stage_fixture
    assert stage() == STAGE
    atomic.assert_called_once_with(durable=True)
    assert cursor.execute.call_args_list[0].args == (
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ",
    )
    scope.assert_called_once_with(WORKSPACE, [PROJECT], ALLOCATION)
    configuration.assert_called_once_with(PROJECT, b"x" * 32, b"y" * 32, initial=False)
    sql, params = cursor.execute.call_args.args
    assert "stage_commissioned_workspace_config" in sql
    assert params[:4] == (WORKSPACE, ALLOCATION, TARGET, ALLOCATION)
    assert json.loads(params[4]) == {"version": 1, "projects": [
        _project_payload(PROJECT, fixture_config(), 30, inbound_key=b"y" * 32),
    ]}
    atomic.return_value.__exit__.assert_called_once()


@pytest.mark.parametrize("change", (
    {"target_id": FOREIGN}, {"project_ids": [str(FOREIGN)]}, {"consumed": 0},
))
def test_stage_rejects_wrong_reservation_before_reading_or_writing_config(stage_fixture, change):
    allocation, _, _, configuration, cursor = stage_fixture
    for name, value in change.items():
        setattr(allocation, name, value)
    with pytest.raises(GoEscrowConflict, match="reservation is no longer current"):
        stage()
    configuration.assert_not_called()
    assert all("stage_commissioned_workspace_config" not in call.args[0]
               for call in cursor.execute.call_args_list)


@pytest.fixture
def publisher_fixture():
    target = MagicMock()
    cursor = target.cursor.return_value.__enter__.return_value
    cursor.fetchone.side_effect = [("",), None]
    with (
        patch(f"{MODULE}.connection") as connection,
        patch(f"{MODULE}._target_identity", return_value=TARGET) as identity,
    ):
        connection.in_atomic_block = False
        yield target, cursor, connection, identity


def publish(target, **kwargs):
    publish_staged_configuration(target, **{
        "workspace_id": WORKSPACE, "allocation_id": ALLOCATION, "expected_target_id": TARGET,
        "handoff_epoch": ALLOCATION, "stage_id": STAGE, **kwargs,
    })


def test_publish_uses_only_the_restricted_operation(publisher_fixture):
    target, cursor, _, identity = publisher_fixture
    publish(target)
    identity.assert_called_once_with(target)
    target.transaction.assert_called_once()
    assert cursor.execute.call_args_list[0].args == (
        "SET TRANSACTION ISOLATION LEVEL READ COMMITTED",
    )
    sql, parameters = cursor.execute.call_args.args
    assert "publish_commissioned_workspace_config" in sql
    assert parameters == (WORKSPACE, ALLOCATION, TARGET, ALLOCATION, STAGE)
    target.transaction.return_value.__exit__.assert_called_once()


@pytest.mark.parametrize("failure", ("source_transaction", "wrong_database", "zero_stage"))
def test_publish_refuses_invalid_binding_before_target_write(publisher_fixture, failure):
    target, cursor, connection, identity = publisher_fixture
    kwargs = {}
    if failure == "source_transaction":
        connection.in_atomic_block = True
    elif failure == "wrong_database":
        identity.return_value = FOREIGN
    else:
        kwargs["stage_id"] = UUID(int=0)
    with pytest.raises(GoEscrowConflict):
        publish(target, **kwargs)
    cursor.execute.assert_not_called()
    target.transaction.assert_not_called()

@override_settings(WEBHOOK_INGRESS_ENCRYPTION_KEY="MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")
def test_stage_replay_digest_matches_scoped_request_without_exposing_token(stage_fixture):
    from apps.controlplane.go_dashboard_replay_key import replay_credential

    cursor = stage_fixture[-1]
    cursor.fetchone.side_effect = [(True,), (STAGE,), None]
    assert stage() == STAGE
    encoded = cursor.execute.call_args.args[1][4]
    token, digest = replay_credential(PROJECT, WORKSPACE, ALLOCATION)
    assert token not in encoded
    assert json.loads(encoded)["projects"][0]["dashboard_replay_digest"] == digest.hex()
