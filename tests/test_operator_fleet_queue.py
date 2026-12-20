from unittest.mock import Mock
from uuid import UUID

import pytest
from django.contrib.auth import get_user_model

from apps.operator_dashboard import fleet_queue
from tests.test_operator_dashboard import EMAIL, access_assertion  # noqa: F401

URL = "/internal/operator/delivery/?view=go_fleet_queue"


def response(projects, next_cursor=None):
    return {
        "contractVersion": 1,
        "asOf": "2026-12-19T20:00:00Z",
        "projects": projects,
        "next": next_cursor,
    }


def queue_row(index):
    return {
        "projectId": str(UUID(int=index)), "queueLowerBound": None,
        "queue": {"due": 1, "scheduled": 2, "delivering": 3, "expired": 1, "oldest_due_seconds": 8},
        "payload": "not forwarded",
    }


@pytest.mark.django_db
def test_fleet_queue_is_private_bounded_and_projects_only(
    client, monkeypatch, access_assertion,  # noqa: F811
):
    get_user_model().objects.create_user(username="fleet-ops", email=EMAIL, is_staff=True)
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    rows = [queue_row(i) for i in range(1, 21)]
    rows[2] = {"projectId": rows[2]["projectId"], "queue": None, "queueLowerBound": 1001}
    cursor = rows[-1]["projectId"]
    read = Mock(return_value=response(rows, cursor))
    monkeypatch.setattr(fleet_queue, "_read_fleet_queue", read)
    assert client.get(URL).status_code == 403
    assert client.get(URL + "&after=bad", headers=headers).status_code == 400
    read.assert_not_called()
    result = client.get(URL, headers=headers)
    assert result.status_code == 200, result.content
    assert result.headers["Cache-Control"] == "private, no-store"
    assert result.json()["coverage"] == "active_commissioned_production_outbox"
    assert result.json()["next"] == cursor
    assert len(result.json()["projects"]) == 20
    assert result.json()["projects"][2] == rows[2]
    assert "not forwarded" not in result.content.decode()
    read.assert_called_once_with(None)
    read.return_value = response([queue_row(21)])
    assert client.get(URL + f"&after={cursor}", headers=headers).status_code == 200
    read.assert_called_with(UUID(cursor))


@pytest.mark.django_db
def test_fleet_queue_never_substitutes_zero_when_unconfigured_or_inconsistent(
    client, settings, monkeypatch, access_assertion,  # noqa: F811
):
    get_user_model().objects.create_user(username="fleet-ops", email=EMAIL, is_staff=True)
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    settings.HOOKSTRIDE_OPS_GO_FLEET_READ_DSN = ""
    assert client.get(URL, headers=headers).status_code == 503
    for value in (
        response([queue_row(2), queue_row(1)]),
        response([queue_row(1)], str(UUID(int=1))),
        response([{**queue_row(1), "queue": None, "queueLowerBound": 1000}]),
    ):
        monkeypatch.setattr(fleet_queue, "_read_fleet_queue", Mock(return_value=value))
        assert client.get(URL, headers=headers).status_code == 503
