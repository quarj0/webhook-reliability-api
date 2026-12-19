from datetime import UTC, timedelta
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.billing.models import WorkspaceGoAllocation
from apps.webhooks.models import Account, Project
from tests.test_operator_dashboard import EMAIL, access_assertion  # noqa: F401

BASE = "/internal/operator/workspaces/?view=go_allowance"


@pytest.mark.django_db
def test_go_allowance_distinguishes_reservation_and_observed_consumption(
    client, access_assertion,  # noqa: F811
):
    get_user_model().objects.create_user(username="allowance-ops", email=EMAIL, is_staff=True)
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    now = timezone.now().astimezone(UTC)
    month = now.date().replace(day=1)
    account = Account.objects.create(slug="alloc", name="Allowance")
    other = Account.objects.create(slug="other-alloc", name="Other allowance")
    project = Project.objects.create(
        account=account, slug="handed-off", name="Handed off", django_admission_epoch=uuid4(),
    )
    target_id = uuid4()
    allocation = WorkspaceGoAllocation.objects.create(
        workspace=account, month=month, source="free", epoch=1, units=500,
        target_id=target_id, expires_at=now + timedelta(days=1), project_ids=[str(project.pk)],
        observed_consumed=42, usage_observed_at=now - timedelta(seconds=60),
    )
    WorkspaceGoAllocation.objects.create(
        workspace=other, month=month, source="free", epoch=1, units=77777,
        expires_at=now + timedelta(days=1), project_ids=[],
    )

    url = f"{BASE}&workspace={account.pk}"
    assert client.get(url).status_code == 403
    assert client.get(BASE, headers=headers).status_code == 400
    duplicate = f"{url}&workspace={other.pk}"
    assert client.get(duplicate, headers=headers).status_code == 400
    assert client.get(f"{BASE}&workspace={uuid4()}", headers=headers).status_code == 404
    assert client.post(url, {}, headers=headers).status_code == 405
    response = client.get(url, headers=headers)
    assert response.status_code == 200, response.content
    assert response.headers["Cache-Control"] == "private, no-store"
    assert "77777" not in response.content.decode()
    assert str(target_id) not in response.content.decode()
    assert str(project.pk) not in response.content.decode()
    result = response.json()
    assert result["workspaceId"] == str(account.pk)
    assert result["goProjectRecorded"] is True
    assert result["liveAvailableUnits"] is None
    assert result["liveQuotaConfirmed"] is False
    assert result["allocation"]["id"] == str(allocation.pk)
    assert result["allocation"]["sourceReservedUnits"] == 500
    assert result["allocation"]["lastObservedConsumed"] == 42
    assert result["allocation"]["finalConsumed"] is None
    assert result["allocation"]["state"] == "reserved"
    assert result["allocation"]["lastConfirmedPublication"] is None

    WorkspaceGoAllocation.objects.filter(pk=allocation.pk).update(
        target_observed_units=450, target_units_observed_at=now - timedelta(seconds=60),
    )
    observed = client.get(url, headers=headers).json()["allocation"]
    assert observed["sourceReservedUnits"] == 500
    assert observed["lastConfirmedPublication"]["units"] == 450

    WorkspaceGoAllocation.objects.filter(pk=allocation.pk).update(
        consumed=50, observed_consumed=None,
    )
    settled = client.get(url, headers=headers).json()
    assert settled["allocation"]["state"] == "settled"
    assert settled["allocation"]["finalConsumed"] == 50
    assert settled["liveAvailableUnits"] is None


@pytest.mark.django_db
def test_go_allowance_does_not_infer_capacity_from_a_project(
    client, settings, access_assertion,  # noqa: F811
):
    get_user_model().objects.create_user(username="allowance-ops", email=EMAIL, is_staff=True)
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    account = Account.objects.create(slug="pilot", name="Pilot")
    project = Project.objects.create(account=account, slug="p", name="P")
    settings.GO_DASHBOARD_PROJECT_ID = str(project.pk)
    response = client.get(f"{BASE}&workspace={account.pk}", headers=headers)
    assert response.status_code == 200, response.content
    assert response.json()["goProjectRecorded"] is True
    assert response.json()["allocation"] is None
    assert response.json()["liveAvailableUnits"] is None
