"""Provider writes below are fully isolated with HTTP fixtures."""

import json
import uuid
from datetime import timedelta

import httpx
import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.operator_dashboard import status_provider, status_provider_read
from apps.operator_dashboard.models import OpsIncident, OpsMaintenance, OpsStatusPublication

from .test_operator_dashboard import EMAIL, access_assertion  # noqa: F401


@pytest.fixture
def publication_config(settings):
    settings.HOOKSTRIDE_OPS_STATUS_PUBLISH_ENABLED = True
    settings.HOOKSTRIDE_OPS_STATUS_PAGE_ID = "805"
    settings.HOOKSTRIDE_OPS_STATUS_TOKEN = "fixture-only"
    settings.HOOKSTRIDE_OPS_STATUS_RESOURCES = '{"Dashboard": "406", "Database": "407"}'


def _operator(make_assertion, *, supervisor=True):
    get_user_model().objects.create_user(
        username="operator-publish", email=EMAIL, is_staff=True, is_superuser=supervisor,
    )
    return {"X-Hookstride-Operator-Assertion": make_assertion()}


def _incident():
    return OpsIncident.objects.create(
        id=uuid.uuid4(), title="Private incident title", component="Dashboard", severity="minor",
    )


def _provider_mock(monkeypatch, responder):
    calls = []

    def handle(request):
        assert request.url.host == "uptime.betterstack.com"
        assert request.headers["Authorization"] == "Bearer fixture-only"
        body = json.loads(request.content)
        calls.append((request, body))
        return responder(request, body)

    monkeypatch.setattr(status_provider, "_client", httpx.Client(
        transport=httpx.MockTransport(handle), follow_redirects=False, trust_env=False,
    ))
    return calls


def _ack(request, body, *, page_id=805):
    data = {"id": "101", "type": "status_report", "attributes": {"status_page_id": page_id}}
    if request.method == "PATCH":
        data["attributes"].update(report_type="maintenance", ends_at=body["ends_at"])
        return httpx.Response(200, json={"data": data})
    if request.url.path.endswith("/status-updates"):
        data.update(id="102", type="status_update", attributes={"status_report_id": 101})
    else:
        data["attributes"]["report_type"] = body["report_type"]
    data["attributes"]["affected_resources"] = body["affected_resources"]
    if "ends_at" in body:
        data["attributes"]["ends_at"] = body["ends_at"]
    return httpx.Response(201, json={"data": data})


@pytest.mark.django_db
def test_publication_is_explicit_versioned_and_does_not_duplicate(
    client, monkeypatch, access_assertion, publication_config,  # noqa: F811
):
    incident = _incident()
    headers = _operator(access_assertion)
    calls = _provider_mock(monkeypatch, _ack)
    url = f"/internal/operator/incidents/{incident.pk}/publish/"
    value = {
        "version": 1, "publicTitle": "Dashboard degraded",
        "publicMessage": "We are investigating.", "impact": "degraded",
    }
    assert client.post(url, value, content_type="application/json").status_code == 403
    assert client.get(url, headers=headers).json()["publicationState"] == "unpublished"
    assert not calls
    def request(body):
        return client.post(url, body, headers=headers, content_type="application/json")

    assert request({**value, "version": 2}).status_code == 409
    created = request(value)
    assert created.status_code == 200, created.content
    assert created.json()["publicVersion"] == 1
    assert len(calls) == 1
    assert calls[0][1] == {
        "title": "Dashboard degraded", "message": "We are investigating.",
        "report_type": "manual", "notify_subscribers": False,
        "affected_resources": [{"status_page_resource_id": "406", "status": "degraded"}],
    }
    assert request(value).json() == created.json()
    assert request({**value, "publicMessage": "Another message."}).status_code == 409
    assert len(calls) == 1
    assert client.get("/internal/operator/incidents/", headers=headers).json()["incidents"][0][
        "publishedToStatusPage"
    ] is True
    incident.version = 2
    incident.status = "resolved"
    incident.save(update_fields=["version", "status"])
    resolved = {"version": 2, "impact": "resolved", "publicMessage": "Service recovered."}
    assert request(resolved).json()["publicVersion"] == 2
    assert calls[1][0].url.path.endswith("/101/status-updates")
    assert calls[1][1]["notify_subscribers"] is False
    assert LogEntry.objects.filter(change_message="ops:incident.publication_confirmed").count() == 2


@pytest.mark.django_db
def test_publication_fails_closed_for_disabled_or_ambiguous_provider_state(
    client, monkeypatch, settings, access_assertion, publication_config,  # noqa: F811
):
    incident = _incident()
    headers = _operator(access_assertion)
    calls = _provider_mock(monkeypatch, lambda r, b: _ack(r, b, page_id=999))
    url = f"/internal/operator/incidents/{incident.pk}/publish/"
    value = {
        "version": 1, "publicTitle": "Dashboard degraded",
        "publicMessage": "We are investigating.", "impact": "degraded",
    }
    settings.HOOKSTRIDE_OPS_STATUS_PUBLISH_ENABLED = False
    response = client.post(url, value, headers=headers, content_type="application/json")
    assert response.status_code == 503
    assert not OpsStatusPublication.objects.exists() and not calls
    settings.HOOKSTRIDE_OPS_STATUS_PUBLISH_ENABLED = True
    response = client.post(url, value, headers=headers, content_type="application/json")
    assert response.status_code == 503
    assert client.get(url, headers=headers).json()["publicationState"] == "uncertain"
    response = client.post(url, value, headers=headers, content_type="application/json")
    assert response.status_code == 409
    assert len(calls) == 1


@pytest.mark.django_db
def test_maintenance_publishes_window_and_explicit_shortening(
    client, monkeypatch, access_assertion, publication_config,  # noqa: F811
):
    headers = _operator(access_assertion, supervisor=False)
    now = timezone.now()
    item = OpsMaintenance.objects.create(
        id=uuid.uuid4(), title="Private title", component="Database", message="Private description",
        window_start=now + timedelta(minutes=10), window_end=now + timedelta(hours=1),
    )
    calls = _provider_mock(monkeypatch, _ack)
    url = f"/internal/operator/maintenance/{item.pk}/publish/"
    schedule = {
        "action": "schedule", "publicTitle": "Database maintenance",
        "publicMessage": "Expect intermittent delays.",
    }
    response = client.post(url, schedule, headers=headers, content_type="application/json")
    assert response.status_code == 403
    assert not calls
    get_user_model().objects.filter(email=EMAIL).update(is_superuser=True)
    posted = client.post(url, schedule, headers=headers, content_type="application/json")
    assert posted.status_code == 200, posted.content
    assert posted.json()["publicVersion"] == 1
    assert calls[0][1]["ends_at"] == item.window_end.isoformat()
    item.completed_at = item.window_start + timedelta(minutes=10)
    item.save(update_fields=["completed_at"])
    monkeypatch.setattr(timezone, "now", lambda: item.completed_at + timedelta(seconds=1))
    closed = client.post(
        url, {"action": "complete"}, headers=headers, content_type="application/json",
    )
    assert closed.status_code == 200, closed.content
    assert closed.json()["publicVersion"] == 2
    assert calls[1][0].method == "PATCH"
    assert calls[1][1]["ends_at"] == item.completed_at.isoformat()


@pytest.mark.django_db
def test_external_reports_read_only_separate_token_and_scope(
    client, settings, monkeypatch, access_assertion,  # noqa: F811
):
    settings.HOOKSTRIDE_OPS_STATUS_PUBLISH_ENABLED = False
    settings.HOOKSTRIDE_OPS_STATUS_PAGE_ID = "805"
    settings.HOOKSTRIDE_OPS_STATUS_READ_TOKEN = "fixture-read-only"
    headers = _operator(access_assertion, supervisor=False)
    status_attrs = {
        "status_page_id": 805, "title": "Delivery monitor", "report_type": "automatic",
        "starts_at": "2026-12-19T12:00:00Z", "ends_at": None, "aggregate_state": "degraded",
    }
    data = {"id": "281", "type": "status_report", "attributes": status_attrs}
    calls = []

    def handle(request):
        assert request.url.host == "uptime.betterstack.com"
        assert request.headers["Authorization"] == "Bearer fixture-read-only"
        assert request.method == "GET"
        calls.append(request.url)
        if request.url.path.endswith("/281"):
            return httpx.Response(200, json={"data": data, "included": [{
                "id": "201", "type": "status_update", "attributes": {
                    "status_report_id": 281, "message": "Monitoring confirmed the delay.",
                    "published_at": "2026-12-19T12:02:00Z",
                },
            }]})
        return httpx.Response(200, json={
            "data": [data], "pagination": {"next": "https://not-followed.invalid/"},
        })

    monkeypatch.setattr(status_provider_read, "_client", httpx.Client(
        transport=httpx.MockTransport(handle), trust_env=False, follow_redirects=False,
    ))
    url = "/internal/operator/incidents/provider/"
    assert client.get(url).status_code == 403 and not calls
    assert client.get(url + "invalid/", headers=headers).status_code == 404
    response = client.get(url, headers=headers)
    assert response.status_code == 200, response.content
    row = response.json()["incidents"][0]
    assert row["source"] == "betterstack" and row["severity"] is None and row["status"] is None
    assert response.json()["next_page"] == 2
    assert len(calls) == 1
    response = client.get(url + "281/", headers=headers)
    assert response.status_code == 200, response.content
    assert response.json()["updates"][0]["message"] == "Monitoring confirmed the delay."
    status_attrs["status_page_id"] = 999
    assert client.get(url, headers=headers).status_code == 503
