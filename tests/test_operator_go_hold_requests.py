from datetime import UTC, timedelta
from uuid import uuid4

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.billing.models import WorkspaceGoAllocation
from apps.operator_dashboard.models import OpsGoDestinationHoldRequest, OpsGoWorkspaceHoldRequest
from apps.webhooks.models import Account, DjangoDeliveryHold, Endpoint, Project
from tests.test_operator_dashboard import EMAIL, access_assertion  # noqa: F401


@pytest.mark.django_db
def test_ops_go_destination_pause_is_scoped_versioned_intent_not_applied(
    client, settings, access_assertion,  # noqa: F811
):
    staff = get_user_model().objects.create_user(username="go-hold", email=EMAIL, is_staff=True)
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    workspace = Account.objects.create(slug="scope", name="Scope")
    other = Account.objects.create(slug="other", name="Other")
    project = Project.objects.create(
        account=workspace, name="First", slug="first", django_admission_epoch=uuid4(),
    )
    endpoint = Endpoint.objects.create(project=project, name="Source", url="https://private.test")
    second = Endpoint.objects.create(project=project, name="Second", url="https://private.test/2")
    url = f"/internal/operator/delivery/destinations/{endpoint.pk}/pause/"
    second_url = f"/internal/operator/delivery/destinations/{second.pk}/pause/"
    payload = {
        "workspaceId": str(workspace.pk), "projectId": str(project.pk),
        "requestId": str(uuid4()), "action": "pause_destination", "reason": "Check receiver.",
    }

    def submit(value, path=url):
        return client.post(path, value, headers=headers, content_type="application/json")

    settings.HOOKSTRIDE_OPS_DJANGO_HOLDS_ENABLED = False
    settings.HOOKSTRIDE_OPS_GO_HOLD_REQUESTS_ENABLED = False
    assert submit(payload).status_code == 403
    staff.is_superuser = True
    staff.save(update_fields=["is_superuser"])
    assert submit(payload).status_code == 503
    settings.HOOKSTRIDE_OPS_GO_HOLD_REQUESTS_ENABLED = True
    assert submit({**payload, "workspaceId": str(other.pk)}).status_code == 404
    assert submit(payload).status_code == 409  # An authority marker alone isn't a grant.
    now = timezone.now().astimezone(UTC)
    allocation = WorkspaceGoAllocation.objects.create(
        workspace=workspace, epoch=2, month=now.date().replace(day=1),
        expires_at=now + timedelta(days=1), source="free", units=100,
        project_ids=[str(project.pk)], target_id=uuid4(),
    )
    first = submit(payload)
    assert first.status_code == 202, first.content
    assert first.json()["status"] == "pending"
    assert first.json()["applied"] is False
    assert first.json()["holdVersion"] is None
    assert submit(payload).json() == first.json()
    assert submit(payload, second_url).status_code == 409
    assert submit({**payload, "reason": "Changed reason"}).status_code == 409
    assert submit({**payload, "requestId": str(uuid4())}).status_code == 409
    assert submit({
        **payload, "action": "resume_destination",
        "requestId": str(uuid4()), "holdVersion": 1,
    }).status_code == 409
    intent = OpsGoDestinationHoldRequest.objects.get()
    assert intent.allocation_id == allocation.pk
    assert intent.target_id == allocation.target_id
    assert intent.handoff_epoch == project.django_admission_epoch
    assert intent.allocation_epoch == allocation.epoch
    assert str(allocation.target_id) not in first.content.decode()
    assert not DjangoDeliveryHold.objects.exists()
    endpoint.refresh_from_db()
    assert endpoint.is_active
    entries = LogEntry.objects.filter(change_message="ops:delivery.destination.pause_requested")
    assert entries.count() == 1


@pytest.mark.django_db
def test_go_resume_requires_current_confirmed_version(client, settings, access_assertion):  # noqa: F811
    staff = get_user_model().objects.create_superuser("go-resume", EMAIL)
    settings.HOOKSTRIDE_OPS_GO_HOLD_REQUESTS_ENABLED = True
    workspace = Account.objects.create(slug="go-resume", name="Go resume")
    project = Project.objects.create(
        account=workspace, name="Production", slug="production", django_admission_epoch=uuid4(),
    )
    endpoint = Endpoint.objects.create(project=project, name="Receiver", url="https://test.invalid")
    now = timezone.now().astimezone(UTC)
    allocation = WorkspaceGoAllocation.objects.create(
        workspace=workspace, epoch=2, month=now.date().replace(day=1),
        expires_at=now + timedelta(hours=1), source="free", units=100,
        project_ids=[str(project.pk)], target_id=uuid4(),
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    url = f"/internal/operator/delivery/destinations/{endpoint.pk}/pause/"
    data = {
        "workspaceId": str(workspace.pk), "projectId": str(project.pk),
        "requestId": str(uuid4()), "action": "pause_destination", "reason": "Protect receiver.",
    }

    def submit(payload):
        return client.post(url, payload, headers=headers, content_type="application/json")

    sibling = Endpoint.objects.create(project=project, name="Peer", url="https://peer.invalid")

    def projection():
        response = client.get("/internal/operator/workspaces/?q=go-resume", headers=headers)
        assert response.status_code == 200, response.content
        assert str(allocation.target_id) not in response.content.decode()
        rows = response.json()["workspaces"]
        assert len(rows) == 1
        destinations = {row["id"]: row for row in rows[0]["destinations"]}
        assert destinations[str(sibling.pk)]["status"] == "active"
        assert destinations[str(sibling.pk)]["opsHoldVersion"] is None
        row = destinations[str(endpoint.pk)]
        return row["status"], row["opsHoldVersion"]

    assert submit(data).status_code == 202
    assert projection() == ("active", None)  # Pending pause is not a confirmed fence.
    pause = OpsGoDestinationHoldRequest.objects.get(request_id=data["requestId"])
    assert pause.actor_id == staff.pk
    resume = {**data, "action": "resume_destination", "holdVersion": 1, "requestId": str(uuid4())}
    assert submit(resume).status_code == 409
    OpsGoDestinationHoldRequest.objects.filter(pk=pause.pk).update(
        fence_version=1, fence_confirmed_at=now, confirmed_delivery_epoch=4,
    )
    assert projection() == ("paused", 1)  # Use the confirmed runtime version, not a Django ID.
    assert not DjangoDeliveryHold.objects.exists()
    assert submit({**resume, "holdVersion": 2}).status_code == 409
    # A stale allocation is not authority to resume even though the last confirmed
    # pause remains visible. Restore the test-only allocation before continuing.
    allocation.refund_seal_requested_at = now
    allocation.save(update_fields=["refund_seal_requested_at"])
    assert projection() == ("paused", None)
    assert submit(resume).status_code == 409
    allocation.refund_seal_requested_at = None
    allocation.save(update_fields=["refund_seal_requested_at"])
    assert projection() == ("paused", 1)

    endpoint.is_active = False
    endpoint.save(update_fields=["is_active"])
    assert submit(resume).status_code == 202
    assert projection() == ("paused", None)  # Unconfirmed release cannot advertise a resume.
    assert submit(resume).status_code == 202
    assert submit({**resume, "requestId": str(uuid4())}).status_code == 409
    assert submit({**resume, "holdVersion": 2}).status_code == 409
    release = OpsGoDestinationHoldRequest.objects.get(request_id=resume["requestId"])
    assert release.allocation_id == allocation.pk
    assert release.expected_hold_version == 1
    OpsGoDestinationHoldRequest.objects.filter(pk=release.pk).update(
        fence_version=2, fence_confirmed_at=now, confirmed_delivery_epoch=4,
    )
    assert submit(resume).json()["status"] == "fence_released"
    assert projection() == ("paused", None)  # Independent disable is preserved after release.
    assert submit({**resume, "requestId": str(uuid4())}).status_code == 409
    endpoint.refresh_from_db()
    assert endpoint.is_active is False
    assert submit({**data, "requestId": str(uuid4())}).status_code == 409
    assert submit(data).json()["status"] == "fence_confirmed"  # Historical receipt.

    endpoint.is_active = True
    endpoint.save(update_fields=["is_active"])
    assert projection() == ("active", None)
    next_pause = {**data, "requestId": str(uuid4())}
    assert submit(next_pause).status_code == 202
    assert OpsGoDestinationHoldRequest.objects.get(
        request_id=next_pause["requestId"],
    ).expected_hold_version == 2


@pytest.mark.django_db
def test_workspace_projection_keeps_go_version_distinct_from_django_hold(
    client, access_assertion,  # noqa: F811
):
    staff = get_user_model().objects.create_superuser("go-workspace-view", EMAIL)
    workspace = Account.objects.create(slug="go-workspace-view", name="Go view", is_active=False)
    project = Project.objects.create(
        account=workspace, name="Production", slug="production", django_admission_epoch=uuid4(),
    )
    now = timezone.now().astimezone(UTC)
    allocation = WorkspaceGoAllocation.objects.create(
        workspace=workspace, epoch=2, month=now.date().replace(day=1),
        expires_at=now + timedelta(hours=1), source="free", units=100,
        project_ids=[str(project.pk)], target_id=uuid4(),
    )
    hold = DjangoDeliveryHold.objects.create(
        pk=987, workspace=workspace, account_activation_revision=workspace.activation_revision,
    )
    intent = OpsGoWorkspaceHoldRequest.objects.create(
        workspace=workspace, allocation=allocation, target_id=allocation.target_id,
        handoff_epoch=project.django_admission_epoch, allocation_epoch=allocation.epoch,
        project_ids=allocation.project_ids, actor_id=staff.pk, request_id=uuid4(),
        reason="Check workspace.", go_fenced_at=now, coordinated_at=now, go_hold_version=1,
        delivery_epoch=4, django_hold_id=hold.pk,
        account_activation_revision=workspace.activation_revision,
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}

    def version():
        response = client.get("/internal/operator/workspaces/?q=go-workspace-view", headers=headers)
        assert response.status_code == 200, response.content
        row = response.json()["workspaces"][0]
        assert row["status"] == "suspended"
        return row["opsHoldVersion"]

    assert hold.pk != intent.go_hold_version
    assert version() == 1
    # A mismatched activation revision is no longer restore authority.
    OpsGoWorkspaceHoldRequest.objects.filter(pk=intent.pk).update(
        account_activation_revision=workspace.activation_revision + 1,
    )
    assert version() is None
