from datetime import UTC, timedelta
from uuid import uuid4

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.billing.models import WorkspaceGoAllocation
from apps.operator_dashboard.models import OpsGoWorkspaceHoldRequest
from apps.webhooks.models import Account, DjangoDeliveryHold, Project
from tests.test_operator_dashboard import EMAIL, access_assertion  # noqa: F401


@pytest.mark.django_db
def test_go_workspace_hold_is_pending_only_for_complete_commissioned_projects(
    client, settings, access_assertion,  # noqa: F811
):
    settings.HOOKSTRIDE_OPS_DJANGO_HOLDS_ENABLED = False
    settings.HOOKSTRIDE_OPS_GO_WORKSPACE_HOLD_REQUESTS_ENABLED = False
    staff = get_user_model().objects.create_user(username="go-ws-hold", email=EMAIL, is_staff=True)
    workspace = Account.objects.create(slug="go-hold", name="Go hold")
    unrelated = Account.objects.create(slug="unrelated", name="Unrelated")
    epoch = uuid4()
    first = Project.objects.create(
        account=workspace, name="One", slug="one", django_admission_epoch=epoch,
    )
    second = Project.objects.create(
        account=workspace, name="Two", slug="two", django_admission_epoch=epoch,
    )
    payload = {
        "workspaceId": str(workspace.pk), "requestId": str(uuid4()),
        "action": "suspend_workspace", "reason": "Investigate errors.",
    }
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}

    def submit(data=payload, slug=workspace.slug):
        return client.post(
            f"/internal/operator/workspaces/{slug}/actions/", data, headers=headers,
            content_type="application/json",
        )

    assert submit().status_code == 403
    staff.is_superuser = True
    staff.save(update_fields=["is_superuser"])
    assert submit().status_code == 503
    settings.HOOKSTRIDE_OPS_GO_WORKSPACE_HOLD_REQUESTS_ENABLED = True
    assert submit(slug=unrelated.slug).status_code == 404
    assert submit().status_code == 409

    now = timezone.now().astimezone(UTC)
    allocation = WorkspaceGoAllocation.objects.create(
        workspace=workspace, epoch=1, month=now.date().replace(day=1),
        expires_at=now+timedelta(hours=1), source="free", units=25,
        project_ids=[str(first.pk)], target_id=uuid4(),
    )
    assert submit().status_code == 409  # A partial scope must not be actionable.
    allocation.project_ids = [str(second.pk), str(first.pk)]
    allocation.save(update_fields=["project_ids"])
    first_receipt = submit()
    assert first_receipt.status_code == 202, first_receipt.content
    assert first_receipt.json()["applied"] is False
    assert first_receipt.json()["holdVersion"] is None
    assert str(allocation.target_id) not in first_receipt.content.decode()
    assert submit().json() == first_receipt.json()
    assert submit({**payload, "requestId": str(uuid4())}).status_code == 409
    assert submit({**payload, "reason": "Other reason"}).status_code == 409
    assert submit({
        **payload, "action": "restore_workspace", "holdVersion": 1,
    }).status_code == 409
    intent = OpsGoWorkspaceHoldRequest.objects.get()
    assert intent.project_ids == sorted([str(first.pk), str(second.pk)])
    assert intent.handoff_epoch == epoch
    assert intent.allocation_id == allocation.pk
    assert LogEntry.objects.filter(change_message="ops:workspace.suspension_requested").count() == 1
    workspace.refresh_from_db()
    assert workspace.is_active
    assert not DjangoDeliveryHold.objects.exists()

    Project.objects.create(account=workspace, name="Legacy", slug="legacy")
    assert submit().status_code == 409  # Do not re-confirm after a scope change.


@pytest.mark.django_db
def test_restore_requires_owned_version_and_uses_immutable_request_identity(
    client, settings, access_assertion,  # noqa: F811
):
    settings.HOOKSTRIDE_OPS_GO_WORKSPACE_HOLD_REQUESTS_ENABLED = True
    staff = get_user_model().objects.create_superuser(username="go-restore", email=EMAIL)
    workspace = Account.objects.create(slug="go-restore", name="Go restore", is_active=False)
    epoch = uuid4()
    project = Project.objects.create(
        account=workspace, name="One", slug="one", django_admission_epoch=epoch,
    )
    # Force the unrelated global Django hold id to differ from Go version 1.
    peer = Account.objects.create(slug="peer-version", name="Peer")
    DjangoDeliveryHold.objects.create(workspace=peer)
    hold = DjangoDeliveryHold.objects.create(workspace=workspace)
    assert hold.pk != 1
    now = timezone.now().astimezone(UTC)
    allocation = WorkspaceGoAllocation.objects.create(
        workspace=workspace, epoch=1, month=now.date().replace(day=1),
        expires_at=now+timedelta(hours=1), source="free", units=25,
        project_ids=[str(project.pk)], target_id=uuid4(),
    )
    suspended = OpsGoWorkspaceHoldRequest.objects.create(
        workspace=workspace, allocation=allocation, target_id=allocation.target_id,
        handoff_epoch=epoch, allocation_epoch=1, project_ids=allocation.project_ids,
        request_id=uuid4(), actor_id=staff.pk, reason="Held", go_hold_version=1,
        django_hold_id=hold.pk, delivery_epoch=4, coordinated_at=now, go_fenced_at=now,
        account_activation_revision=workspace.activation_revision,
    )
    payload = {
        "workspaceId": str(workspace.pk), "requestId": str(uuid4()),
        "action": "restore_workspace", "reason": "Safe now.", "holdVersion": 1,
    }
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}

    def submit(data):
        return client.post(
            f"/internal/operator/workspaces/{workspace.slug}/actions/", data, headers=headers,
            content_type="application/json",
        )

    listing = client.get("/internal/operator/workspaces/", headers=headers)
    assert listing.status_code == 200, listing.content
    projection = next(row for row in listing.json()["workspaces"] if row["id"] == str(workspace.pk))
    assert projection["opsHoldVersion"] == suspended.go_hold_version == 1
    assert submit({**payload, "holdVersion": hold.pk}).status_code == 409
    assert submit({**payload, "requestId": str(suspended.request_id)}).status_code == 409
    receipt = submit(payload)
    assert receipt.status_code == 202, receipt.content
    assert receipt.json()["action"] == "restore_workspace"
    assert receipt.json()["applied"] is False
    assert submit(payload).json() == receipt.json()
    assert submit({**payload, "reason": "Different."}).status_code == 409
    assert submit({**payload, "requestId": str(uuid4())}).status_code == 409
    workspace.refresh_from_db()
    assert not workspace.is_active
    assert DjangoDeliveryHold.objects.filter(pk=hold.pk).exists()
    assert OpsGoWorkspaceHoldRequest.objects.count() == 2
