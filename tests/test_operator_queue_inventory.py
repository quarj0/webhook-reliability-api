from datetime import timedelta
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.utils import timezone

from apps.events import go_history
from apps.webhooks.models import Account, Endpoint, Event, Project
from tests.test_operator_dashboard import EMAIL, access_assertion  # noqa: F401

URL = "/internal/operator/delivery/?view=queue_inventory"


@pytest.mark.django_db
def test_queue_inventory_pages_by_project_and_separates_authorities(
    client, settings, monkeypatch, access_assertion,  # noqa: F811
):
    staff = get_user_model().objects.create_user(
        username="inventory-ops", email=EMAIL, is_staff=True,
    )
    account = Account.objects.create(slug="inventory", name="Queue inventory")
    projects = [
        Project.objects.create(
            pk=UUID(int=index), account=account, slug=f"p-{index}", name=f"Project {index}",
            is_active=index != 1,
        )
        for index in range(1, 28)
    ]
    settings.GO_DASHBOARD_PROJECT_ID = str(projects[2].pk)
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    assert client.get(URL).status_code == 403
    staff.is_staff = False
    staff.save(update_fields=["is_staff"])
    assert client.get(URL, headers=headers).status_code == 403
    staff.is_staff = True
    staff.save(update_fields=["is_staff"])
    go_read = Mock(side_effect=AssertionError("Inventory must not fan out to Go"))
    monkeypatch.setattr(go_history, "delivery_metrics", go_read)
    now = timezone.now()
    for project in projects[:3]:
        endpoint = Endpoint.objects.create(project=project, name="Receiver", url="https://private.test")
        for state, next_attempt, lease in (
            (Event.Status.PENDING, now - timedelta(seconds=60), None),
            (Event.Status.PENDING, now + timedelta(hours=1), None),
            (Event.Status.DELIVERING, None, now - timedelta(hours=1)),
            (Event.Status.DELIVERING, None, now + timedelta(hours=1)),
            (Event.Status.DELIVERED, None, None),
        ):
            Event.objects.create(
                endpoint=endpoint, status=state, payload={"private": "internal fixture value"},
                event_type="test.event", next_attempt_at=next_attempt, delivery_lease_until=lease,
            )
    # Seed historical Django rows before the authority handoff, as production does.
    if connection.vendor == "postgresql":
        with connection.cursor() as db:
            db.execute("SET CONSTRAINTS ALL IMMEDIATE")
    Project.objects.filter(pk=projects[1].pk).update(django_admission_epoch=uuid4())
    response = client.get(URL, headers=headers)
    assert response.status_code == 200, response.content
    data = response.json()
    assert data["scope"] == "project_inventory_page"
    assert data["coverage"] == {"django": "observed", "go": "project_lookup_required"}
    assert "no-store" in response.headers["Cache-Control"]
    assert "internal fixture value" not in response.content.decode()
    assert "private.test" not in response.content.decode()
    assert len(data["projects"]) == 25
    django, commissioned, pilot, empty = data["projects"][:4]
    assert django["projectId"] == str(projects[0].pk)
    assert django["active"] is False
    assert django["queue"].pop("oldest_due_seconds") >= 60
    assert django["queue"] == {"due": 1, "scheduled": 1, "delivering": 2, "expired": 1}
    assert commissioned["owner"] == pilot["owner"] == "go"
    assert commissioned["queue"] is pilot["queue"] is None
    assert empty["queue"] == {
        "due": 0, "scheduled": 0, "delivering": 0, "expired": 0, "oldest_due_seconds": None,
    }
    cursor = data["next"]
    assert cursor == str(projects[24].pk)
    response = client.get(f"{URL}&after={cursor}", headers=headers)
    assert response.status_code == 200, response.content
    remainder = response.json()
    assert [row["projectId"] for row in remainder["projects"]] == [str(p.pk) for p in projects[25:]]
    assert remainder["next"] is None
    go_read.assert_not_called()


@pytest.mark.django_db
def test_queue_inventory_rejects_bad_cursor_and_mixed_selectors(
    client, access_assertion,  # noqa: F811
):
    get_user_model().objects.create_user(username="inventory-ops", email=EMAIL, is_staff=True)
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    cursor = uuid4()
    for query in (
        "&after=invalid", f"&after={cursor}&after={cursor}", f"&project={cursor}", "&page=1",
    ):
        assert client.get(URL + query, headers=headers).status_code == 400
