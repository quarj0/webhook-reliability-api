from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from django.utils import timezone

from apps.ingress.models import IncomingReceipt, IncomingSource
from apps.ingress.source_volume import _go_source_volume, source_volume_24h
from apps.webhooks.models import Account, Project


@pytest.mark.django_db
def test_source_volume_counts_receipts_not_routes_and_scopes_project(settings, monkeypatch):
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = "YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE="
    account = Account.objects.create(name="Volume", slug="volume")
    project = Project.objects.create(account=account, name="Own", slug="own")
    peer = Project.objects.create(account=account, name="Peer", slug="peer")

    def source(owner, name, *, go=False):
        return IncomingSource.objects.create(
            project=owner, name=name, provider="custom", routing="rules",
            signing_secret="fixture-only", go_managed=go,
        )

    def receipt(src, key, routes, age=timedelta(hours=1)):
        row = IncomingReceipt.objects.create(
            source=src, external_id=key, original_message_id=uuid4(),
            content_hash="a" * 64, route_count=routes,
        )
        IncomingReceipt.objects.filter(pk=row.pk).update(created_at=timezone.now() - age)

    own = source(project, "Own")
    empty = source(project, "Empty")
    other = source(peer, "Peer")
    managed = source(project, "Go", go=True)
    changed = source(project, "Changed", go=True)
    receipt(own, "unrouted", 0)
    receipt(own, "fanout", 5)
    receipt(own, "old", 1, timedelta(hours=25))
    receipt(other, "foreign", 12)
    receipt(changed, "legacy-transition", 1)

    def read_volume(target, path, params):
        assert target.pk == project.pk
        assert path == "inbound-source-volume/"
        assert set(params) == {("source", str(managed.pk)), ("source", str(changed.pk))}
        return {
            "project": str(project.pk), "coverage_complete": True,
            "counts": {str(managed.pk): 4, str(changed.pk): 2},
        }

    monkeypatch.setattr("apps.ingress.source_volume._read", read_volume)
    result = source_volume_24h(project, [own, empty, other, managed, changed])
    assert result == {
        str(own.pk): 2,
        str(empty.pk): 0,
        str(managed.pk): 4,
        str(changed.pk): None,
    }

    monkeypatch.setattr(
        "apps.ingress.source_volume._read",
        lambda *args: {"project": str(project.pk), "coverage_complete": False, "counts": None},
    )
    assert source_volume_24h(project, [managed]) == {str(managed.pk): None}

    monkeypatch.setattr(
        "apps.ingress.source_volume._read",
        lambda *args: {
            "project": str(peer.pk), "coverage_complete": True,
            "counts": {str(managed.pk): 99},
        },
    )
    assert source_volume_24h(project, [managed]) == {str(managed.pk): None}


def test_go_source_volume_query_is_compatible_with_history_proxy(settings, monkeypatch):
    project_id = uuid4()
    project = SimpleNamespace(id=project_id, pk=project_id)
    ids = [str(uuid4()), str(uuid4())]
    settings.GO_DASHBOARD_ORIGIN = "http://go-fixture.example"
    monkeypatch.setattr(
        "apps.events.go_history.project_history_token", lambda project: "fixture-token",
    )

    def respond(request):
        assert request.url.path == "/api/v1/inbound-source-volume/"
        assert request.url.params.get_list("source") == ids
        assert request.headers["X-Hookstride-Project"] == str(project_id)
        return httpx.Response(
            200,
            headers={"X-Hookstride-Data-Plane": "go"},
            json={
                "project": str(project_id),
                "coverage_complete": True,
                "counts": {ids[0]: 3},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr("apps.events.go_history._client", client)
        assert _go_source_volume(project, ids) == {ids[0]: 3, ids[1]: 0}
