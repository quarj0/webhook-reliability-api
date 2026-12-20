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
