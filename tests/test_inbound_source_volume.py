from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.utils import timezone

from apps.ingress.models import IncomingReceipt, IncomingSource
from apps.ingress.source_volume import source_volume_24h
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


@pytest.mark.django_db
def test_ranked_volume_batches_share_exact_window_and_do_not_fabricate_unknowns(monkeypatch):
    account = Account.objects.create(name="Batch", slug="batch-volume")
    project = Project.objects.create(account=account, name="Own", slug="own")
    peer = Project.objects.create(account=account, name="Peer", slug="peer")
    sources = [
        SimpleNamespace(pk=uuid4(), project_id=project.pk, uses_go=True)
        for _ in range(105)
    ]
    foreign = SimpleNamespace(pk=uuid4(), project_id=peer.pk, uses_go=True)
    end = timezone.now()
    calls = []

    def read_volume(target, path, params):
        assert target.pk == project.pk
        assert path == "inbound-source-volume/"
        assert ("window_end", end.isoformat()) in params
        ids = [value for key, value in params if key == "source"]
        assert len(ids) <= 100
        assert str(foreign.pk) not in ids
        calls.append(ids)
        return {
            "project": str(project.pk),
            "coverage_complete": True,
            "window_start": (end - timedelta(hours=24)).isoformat(),
            "window_end": end.isoformat(),
            "counts": {value: 7 for value in ids},
        }

    monkeypatch.setattr("apps.ingress.source_volume._read", read_volume)
    result = source_volume_24h(project, [*sources, foreign], window_end=end)
    assert len(calls) == 2
    assert len(result) == 105
    assert set(result.values()) == {7}

    def wrong_window(target, path, params):
        payload = read_volume(target, path, params)
        payload["window_end"] = (end - timedelta(seconds=1)).isoformat()
        return payload

    monkeypatch.setattr("apps.ingress.source_volume._read", wrong_window)
    result = source_volume_24h(project, sources, window_end=end)
    assert set(result.values()) == {None}
