import os
from datetime import UTC, timedelta
from urllib.parse import urlparse
from uuid import UUID, uuid4

import psycopg
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone

from apps.billing.models import WorkspaceGoAllocation
from apps.operator_dashboard import go_workspace_hold_publisher as publisher
from apps.operator_dashboard.go_workspace_hold_requests import _workspace_hold_receipt
from apps.operator_dashboard.models import OpsGoWorkspaceHoldRequest
from apps.webhooks.models import Account, DjangoDeliveryHold, Project


def _uid(n):
    return UUID(f"71000000-0000-0000-0000-{n:012d}")


def _create_intent():
    now = timezone.now().astimezone(UTC)
    workspace = Account.objects.create(pk=_uid(2), slug="go-ops", name="Go Ops")
    ids = [_uid(11), _uid(12)]
    for i, pk in enumerate(ids):
        Project.objects.create(
            pk=pk, account=workspace, name=f"Fixture {i}", slug=f"fixture-{i}",
            django_admission_epoch=_uid(5),
        )
    allocation = WorkspaceGoAllocation.objects.create(
        pk=_uid(4), workspace=workspace, epoch=7, month=now.date().replace(day=1),
        target_id=_uid(1), source="free", units=25, expires_at=now + timedelta(hours=1),
        project_ids=[str(p) for p in ids],
    )
    return OpsGoWorkspaceHoldRequest.objects.create(
        workspace=workspace, allocation=allocation, request_id=uuid4(), target_id=_uid(1),
        handoff_epoch=_uid(5), allocation_epoch=7, project_ids=allocation.project_ids,
        reason="Incident review.", actor_id=1,
    )


def _coordinate(target, intent, delivery_epoch=4):
    return publisher.coordinate_workspace_suspension(
        target, workspace_id=intent.workspace_id, request_id=intent.request_id,
        target_id=intent.target_id, delivery_epoch=delivery_epoch,
    )


def test_go_workspace_coordinator_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("HOOKSTRIDE_OPS_GO_WORKSPACE_PUBLISHER_ENABLED", raising=False)
    with pytest.raises(CommandError, match="not configured"):
        call_command("coordinate_ops_go_workspace_suspension", "--workspace", str(_uid(2)),
                     "--target", str(_uid(1)), "--request", str(uuid4()), "--delivery-epoch", "4")


@pytest.mark.django_db(transaction=True)
def test_workspace_coordinator_does_not_report_split_outcome_applied(monkeypatch):
    if connection.vendor != "postgresql":
        pytest.skip("Requires Django PostgreSQL admission guards.")
    intent = _create_intent()

    def seal_during_publication(*_):
        WorkspaceGoAllocation.objects.filter(pk=intent.allocation_id).update(
            refund_seal_requested_at=timezone.now(),
        )
        return 1, timezone.now()

    monkeypatch.setattr(publisher, "_commit_go", seal_during_publication)
    with pytest.raises(publisher.HoldPublicationUnavailable, match="scope or Django drain"):
        _coordinate(None, intent)
    intent.refresh_from_db()
    assert intent.go_fenced_at is None
    assert _workspace_hold_receipt(intent).status_code == 202
    assert Account.objects.get(pk=intent.workspace_id).is_active
    assert not DjangoDeliveryHold.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_workspace_coordinator_recovers_lost_go_response(monkeypatch):
    dsn = os.getenv("HOOKSTRIDE_OPS_GO_WORKSPACE_FIXTURE_DSN")
    if not dsn or connection.vendor != "postgresql":
        pytest.skip("Requires two disposable PostgreSQL databases.")
    parsed = urlparse(dsn)
    assert (parsed.hostname, parsed.path, parsed.username) == (
        "127.0.0.1", "/hookstride_ops_workspace_fixture", "ops_ws_publisher_fixture",
    )
    intent = _create_intent()
    with psycopg.connect(dsn, autocommit=True) as target:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _coordinate(target, intent, delivery_epoch=3)
        commit = publisher._commit_go

        def lose_receipt(*args):
            commit(*args)
            raise psycopg.OperationalError("Simulated lost Go commit response")

        monkeypatch.setattr(publisher, "_commit_go", lose_receipt)
        with pytest.raises(psycopg.OperationalError):
            _coordinate(target, intent)
        assert Account.objects.get(pk=intent.workspace_id).is_active
        assert not DjangoDeliveryHold.objects.exists()
        monkeypatch.setattr(publisher, "_commit_go", commit)
        assert _coordinate(target, intent) == 1
        assert _coordinate(target, intent) == 1
        intent.refresh_from_db()
        assert not Account.objects.get(pk=intent.workspace_id).is_active
        assert DjangoDeliveryHold.objects.get(workspace_id=intent.workspace_id).pk == (
            intent.django_hold_id
        )
        receipt = _workspace_hold_receipt(intent)
        assert receipt.status_code == 200
        assert receipt.data["status"] == "fences_confirmed"
        assert receipt.data["applied"] is False
