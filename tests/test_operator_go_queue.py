from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model

from apps.events import go_history
from apps.operator_dashboard import go_diagnostics
from apps.webhooks.models import Account, Project
from tests.test_operator_dashboard import EMAIL, access_assertion  # noqa: F401


def metrics(project):
    return {
        "project": str(project.pk),
        "window": {"end": "2026-12-19T14:00:00Z"},
        "queue": {
            "due_pending": 5,
            "scheduled_pending": 4,
            "delivering": 3,
            "expired_leases": 2,
            "oldest_due_wait_seconds": 7.9,
            "private": "untrusted value",
        },
        "notes": {"unsafe": "untrusted value"},
    }


@pytest.mark.parametrize("change", [
    {"due_pending": -1},
    {"due_pending": True},
    {"delivering": 1},
    {"oldest_due_wait_seconds": 10**500},
    {"oldest_due_wait_seconds": None},
    {"oldest_due_wait_seconds": float("nan")},
])
def test_invalid_or_inconsistent_queue_is_unavailable(change):
    project = SimpleNamespace(pk=uuid4())
    response = metrics(project)
    response["queue"].update(change)
    reader = SimpleNamespace(delivery_metrics=Mock(return_value=response))
    with pytest.raises(go_diagnostics.HistoryUnavailable):
        go_diagnostics.queue_snapshot(reader, project)


def test_foreign_project_metrics_are_unavailable():
    project = SimpleNamespace(pk=uuid4())
    response = metrics(SimpleNamespace(pk=uuid4()))
    reader = SimpleNamespace(delivery_metrics=Mock(return_value=response))
    with pytest.raises(go_diagnostics.HistoryUnavailable):
        go_diagnostics.queue_snapshot(reader, project)


@pytest.mark.django_db
def test_ops_queue_is_opt_in_scoped_and_minimal(
    client, settings, monkeypatch, access_assertion,  # noqa: F811
):
    user = get_user_model().objects.create_user(username="queue-ops", email=EMAIL, is_staff=True)
    account = Account.objects.create(slug="queue-workspace", name="Queue workspace")
    project = Project.objects.create(account=account, slug="go-project", name="Go project")
    other = Project.objects.create(account=account, slug="other-project", name="Other project")
    settings.GO_DASHBOARD_PROJECT_ID = str(project.pk)
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    read = Mock(return_value=metrics(project))
    monkeypatch.setattr(go_history, "delivery_metrics", read)
    base = "/internal/operator/delivery/?view=queue"
    path = f"{base}&project={project.pk}"
    assert client.get(path).status_code == 403
    assert client.get(base, headers=headers).status_code == 400
    assert client.get(f"{base}&project={other.pk}", headers=headers).status_code == 400
    read.assert_not_called()
    result = client.get(path, headers=headers)
    assert result.status_code == 200, result.content
    read.assert_called_once_with(project, "1")
    assert result.json() == {
        "as_of": datetime(2026, 12, 19, 14, tzinfo=UTC).isoformat().replace("+00:00", "Z"),
        "data_source": "go",
        "scope": "project",
        "projectId": str(project.pk),
        "queue": {"due": 5, "scheduled": 4, "delivering": 3, "expired": 2, "oldest_due_seconds": 7},
    }
    assert "no-store" in result.headers["Cache-Control"]
    assert user.is_staff
