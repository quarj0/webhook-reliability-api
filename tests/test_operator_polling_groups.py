from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from apps.operator_dashboard import go_diagnostics


def snapshot():
    project = SimpleNamespace(pk=uuid4(), account=SimpleNamespace(name="Example workspace"))
    destination = str(uuid4())
    group = {
        "id": str(uuid4()), "group": "finance", "backlog": None,
        "backlogLowerBound": 1001, "oldestSec": 3,
        "floor": "9007199254740993", "health": "Gap risk", "token": "must-not-leak",
    }
    value = {
        "contractVersion": 1, "project": str(project.pk), "destination": destination,
        "asOf": "2026-12-19T15:00:00Z", "groups": [group], "next": None,
    }
    return project, destination, SimpleNamespace(_read=Mock(return_value=value)), value


def test_authoritative_polling_reports_floor_as_string_and_never_exposes_extra_fields():
    project, destination, reader, _ = snapshot()
    result = go_diagnostics.polling_groups(reader, project, destination)
    reader._read.assert_called_once_with(
        project, f"ops/polling/destinations/{destination}/groups/", None, event=True,
    )
    assert result["scope"] == "destination"
    assert result["pollingStreams"] == [{
        "id": reader._read.return_value["groups"][0]["id"],
        "ws": "Example workspace", "group": "finance",
        "backlog": None, "backlogLowerBound": 1001, "oldestSec": 3,
        "floor": "9007199254740993", "health": "Gap risk",
    }]


@pytest.mark.parametrize("field", ["project", "destination", "contractVersion", "next"])
def test_polling_rejects_untrusted_identity_version_and_cursor(field):
    project, destination, reader, value = snapshot()
    value[field] = str(uuid4())
    with pytest.raises(go_diagnostics.HistoryUnavailable):
        go_diagnostics.polling_groups(reader, project, destination)


def test_polling_does_not_manufacture_health_or_numeric_backlog():
    project, destination, reader, value = snapshot()
    value["groups"][0].update(backlog=0, backlogLowerBound=None, oldestSec=None, health=None)
    result = go_diagnostics.polling_groups(reader, project, destination)
    assert result["pollingStreams"][0]["health"] is None
    assert result["pollingStreams"][0]["oldestSec"] is None
    value["groups"][0]["health"] = "Healthy"
    with pytest.raises(go_diagnostics.HistoryUnavailable):
        go_diagnostics.polling_groups(reader, project, destination)
