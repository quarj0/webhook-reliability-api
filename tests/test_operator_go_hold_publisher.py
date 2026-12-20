from datetime import UTC, timedelta
from uuid import UUID, uuid4

import psycopg
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.billing.models import WorkspaceGoAllocation
from apps.operator_dashboard import go_hold_publisher as publisher
from apps.operator_dashboard.go_hold_requests import _receipt
from apps.operator_dashboard.models import OpsGoDestinationHoldRequest
from apps.webhooks.models import Account, Endpoint, Project


def _uid(number):
    return UUID(f"00000000-0000-0000-0000-{number:012d}")


def _create_pause():
    now = timezone.now().astimezone(UTC)
    workspace = Account.objects.create(pk=_uid(2), slug="ops-fence", name="Ops Fence")
    project = Project.objects.create(
        pk=_uid(3), account=workspace, name="Worker", slug="worker",
        django_admission_epoch=_uid(5),
    )
    destination = Endpoint.objects.create(
        pk=_uid(6), project=project, name="Destination", url="https://fixture.invalid",
    )
    allocation = WorkspaceGoAllocation.objects.create(
        pk=_uid(4), workspace=workspace, epoch=7, month=now.date().replace(day=1),
        expires_at=now + timedelta(hours=1), source="free", units=25,
        project_ids=[str(project.pk)], target_id=_uid(1),
    )
    return OpsGoDestinationHoldRequest.objects.create(
        workspace=workspace, project=project, destination=destination, allocation=allocation,
        target_id=_uid(1), handoff_epoch=project.django_admission_epoch, allocation_epoch=7,
        request_id=uuid4(), actor_id=12, reason="Check destination.",
    )


def _publish(target, intent, *, epoch=4, target_id=None):
    return publisher.publish_destination_hold(
        target, workspace_id=intent.workspace_id, request_id=intent.request_id,
        target_id=target_id or intent.target_id, delivery_epoch=epoch,
    )


@pytest.mark.django_db(transaction=True)
def test_publisher_persists_only_aligned_confirmation(monkeypatch):
    intent = _create_pause()
    expected = timezone.now()
    calls = []

    def commit(target, scoped, epoch):
        calls.append((target, scoped, epoch))
        assert scoped.destination_id == intent.destination_id
        assert scoped.expires_at == intent.created_at + publisher.REQUEST_LIFETIME
        return 1, expected

    monkeypatch.setattr(publisher, "_commit_on_target", commit)
    with pytest.raises(publisher.HoldPublicationUnavailable, match="No scoped"):
        _publish(None, intent, target_id=uuid4())
    with pytest.raises(publisher.HoldPublicationUnavailable, match="pinned delivery epoch"):
        _publish(None, intent, epoch=0)
    assert not calls

    assert _publish(None, intent) == 1
    assert _publish(None, intent) == 1
    intent.refresh_from_db()
    assert intent.confirmed_delivery_epoch == 4
    assert intent.fence_confirmed_at == expected
    response = _receipt(intent)
    assert response.status_code == 200
    assert response.data["status"] == "fence_confirmed"
    assert response.data["applied"] is False
    assert response.data["inFlightMayComplete"] is True
    assert str(intent.target_id) not in str(response.data)

    with pytest.raises(publisher.HoldPublicationUnavailable, match="does not match"):
        _publish(None, intent, epoch=5)


@pytest.mark.django_db(transaction=True)
def test_publisher_does_not_confirm_after_local_authority_moves(monkeypatch):
    intent = _create_pause()

    def commit(*_):
        WorkspaceGoAllocation.objects.filter(pk=intent.allocation_id).update(
            refund_seal_requested_at=timezone.now(),
        )
        return 1, timezone.now()

    monkeypatch.setattr(publisher, "_commit_on_target", commit)
    with pytest.raises(publisher.HoldPublicationUnavailable, match="authority changed"):
        _publish(None, intent)
    intent.refresh_from_db()
    assert intent.fence_confirmed_at is None
    assert _receipt(intent).status_code == 202


def test_publisher_command_default_off(monkeypatch):
    monkeypatch.delenv("HOOKSTRIDE_OPS_GO_HOLD_PUBLISHER_ENABLED", raising=False)
    monkeypatch.delenv("HOOKSTRIDE_OPS_GO_HOLD_PUBLISHER_DSN", raising=False)
    with pytest.raises(CommandError, match="not configured"):
        call_command("publish_ops_go_destination_hold", "--workspace", str(_uid(2)),
                     "--request", str(uuid4()), "--target", str(_uid(1)), "--delivery-epoch", "4")


@pytest.mark.django_db(transaction=True)
def test_publisher_lost_ack_and_expiry_on_disposable_go_database(monkeypatch):
    import os
    from urllib.parse import urlparse

    dsn = os.getenv("HOOKSTRIDE_OPS_GO_HOLD_FIXTURE_DSN")
    if not dsn:
        pytest.skip("Requires the isolated destination-publisher rehearsal database.")
    parsed = urlparse(dsn)
    assert parsed.hostname == "127.0.0.1" and parsed.path == "/hookstride_ops_hold_fixture"
    assert parsed.username == "ops_dest_fixture_publisher"
    intent = _create_pause()
    with psycopg.connect(dsn, autocommit=True) as target:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _publish(target, intent, epoch=3)
        original = intent.created_at
        OpsGoDestinationHoldRequest.objects.filter(pk=intent.pk).update(
            created_at=original - timedelta(minutes=11),
        )
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            _publish(target, intent)
        intent.refresh_from_db()
        assert _receipt(intent).data["status"] == "unconfirmed"
        OpsGoDestinationHoldRequest.objects.filter(pk=intent.pk).update(created_at=original)
        commit = publisher._commit_on_target

        def lose_ack(*args):
            commit(*args)
            raise psycopg.OperationalError("simulated lost acknowledgement")

        monkeypatch.setattr(publisher, "_commit_on_target", lose_ack)
        with pytest.raises(psycopg.OperationalError):
            _publish(target, intent)
        intent.refresh_from_db()
        assert intent.fence_confirmed_at is None
        monkeypatch.setattr(publisher, "_commit_on_target", commit)
        assert _publish(target, intent) == 1
        intent.refresh_from_db()
        assert intent.fence_confirmed_at is not None
        assert _publish(target, intent) == 1

        Endpoint.objects.filter(pk=intent.destination_id).update(is_active=False)
        release = OpsGoDestinationHoldRequest.objects.create(
            workspace_id=intent.workspace_id, project_id=intent.project_id,
            destination_id=intent.destination_id, allocation_id=intent.allocation_id,
            target_id=intent.target_id, handoff_epoch=intent.handoff_epoch,
            allocation_epoch=intent.allocation_epoch, request_id=uuid4(), actor_id=12,
            reason="Remove the Ops hold.", action="resume_destination", expected_hold_version=1,
        )
        monkeypatch.setattr(publisher, "_commit_on_target", lose_ack)
        with pytest.raises(psycopg.OperationalError):
            _publish(target, release)
        release.refresh_from_db()
        assert release.fence_confirmed_at is None
        monkeypatch.setattr(publisher, "_commit_on_target", commit)
        assert _publish(target, release) == 2
        assert _publish(target, intent) == 1  # Delayed retry never reapplies the old pause.
        assert _publish(target, release) == 2
        release.refresh_from_db()
        assert _receipt(release).data["status"] == "fence_released"
        release.destination.refresh_from_db()
        assert not release.destination.is_active
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            target.execute("SELECT * FROM hookstride_data.ops_destination_hold_projection")
