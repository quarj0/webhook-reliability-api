"""Regression coverage for the v2 incoming-source capability response."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.core.cache.backends.locmem import LocMemCache
from django.http import QueryDict

from apps.ingress.control_api import IncomingSourcesView
from apps.webhooks.models import Project


def test_incoming_sources_response_exposes_go_capabilities_to_frontend(settings):
    settings.GO_TRUSTED_REFERENCE_ROLLOUT = True
    settings.GO_TRUSTED_REFERENCE_DATABASE_URL = ""
    settings.GO_TRUSTED_REFERENCE_TARGET_ID = ""
    project = Project(
        id=uuid4(), environment=Project.Environment.PRODUCTION, django_admission_epoch=uuid4(),
    )
    source = SimpleNamespace(
        pk=uuid4(),
        name="Stripe",
        provider="stripe",
        routing="rules",
        reference_path="",
        is_active=True,
        created_at="2026-12-16T00:00:00Z",
        uses_go=True,
        connected_destinations=2,
    )
    sources = MagicMock()
    sources.count.return_value = 1
    sources.annotate.return_value = sources
    sources.select_related.return_value = sources
    sources.defer.return_value = sources
    sources.order_by.return_value = [source]

    with (
        patch("apps.ingress.control_api._project", return_value=project),
        patch(
            "apps.ingress.control_api.shopify_ingest_origin",
            return_value="https://go-dev.example.test",
        ),
        patch("apps.ingress.control_api.shopify_setup_available", return_value=True),
        patch("apps.ingress.control_api.cache", LocMemCache(f"capability-contract-{uuid4()}", {})),
        patch("apps.ingress.control_api._ingress_edge.stream") as edge,
        patch("apps.ingress.control_api.reference_publication_ready") as publisher,
        patch("apps.ingress.control_api.IncomingSource.objects.filter", return_value=sources),
        patch("apps.ingress.control_api.ingress_capacity", return_value={"limit": 5}),
        patch("apps.ingress.control_api.advanced_route_available", return_value=False),
        patch(
            "apps.ingress.control_api.source_volume_24h",
            return_value={str(source.pk): 7},
        ) as volume,
    ):
        edge.return_value.__enter__.return_value = SimpleNamespace(
            status_code=404,
            headers={
                "X-Hookstride-Data-Plane": "go",
                "X-Hookstride-Managed-Ingress": "1",
                "X-Hookstride-Trusted-Reference": "v1",
            },
        )
        response = IncomingSourcesView().get(
            SimpleNamespace(query_params=QueryDict()), project_id=str(project.id)
        )

    volume.assert_called_once_with(project, [source])
    assert response.status_code == 200
    assert response.data["go_custom_enabled"] is True
    assert response.data["go_reference_enabled"] is False
    publisher.assert_not_called()
    edge.assert_called_once()  # Only the existing native-provider discovery.
    assert response.data["native_setup_providers"] == []
    assert response.data["shopify_ingest_origin"] == "https://go-dev.example.test"
    assert response.data["ingest_path"] == "/ingest/v2/<source_id>/"
    assert response.data["count"] == 1
    assert response.data["sources"][0]["connected_destinations"] == 2
    assert response.data["sources"][0]["runtime"] == "go"
    assert response.data["sources"][0]["accepted_24h"] == 7
    assert response.data["sources"][0]["ingest_origin"] == "https://go-dev.example.test"


def test_native_setup_never_uses_production_capability_for_testing():
    """An execution-environment fence must precede cache and edge authority."""
    from apps.ingress import control_api
    from apps.webhooks.models import Project

    testing = SimpleNamespace(
        environment=Project.Environment.TESTING,
        django_admission_epoch=uuid4(),
    )
    # Deliberately present Production-looking commissioning details. Neither a
    # workspace grant nor the edge's provider advertisement is Testing authority.
    with (
        patch.object(control_api.cache, "get") as cache_lookup,
        patch.object(control_api._ingress_edge, "stream") as edge_probe,
    ):
        assert control_api._native_setup(testing, "https://edge.example.test") == ("", ())

    cache_lookup.assert_not_called()
    edge_probe.assert_not_called()

def test_native_provider_preview_is_global_to_the_qualified_dev_origin(settings):
    from apps.ingress.native_setup import setup_providers_for_origin

    dev = "https://api-dev.hookstride.com"
    prod = "https://api.hookstride.com"
    base = {"checkout", "sumsub", "standard_webhooks"}

    settings.GO_INBOUND_ORIGIN = dev
    for unwanted in ("", "medusa_cloud", "gitbucket,medusa_cloud"):
        settings.GO_NATIVE_SOURCE_PREVIEW_PROVIDER = unwanted
        assert set(setup_providers_for_origin(dev)) == base

    settings.GO_NATIVE_SOURCE_PREVIEW_PROVIDER = "gitbucket"
    assert set(setup_providers_for_origin(dev)) == {*base, "gitbucket"}
    for inconsistent in (prod, dev + "?foreign=1", dev + "/not-ingress"):
        assert set(setup_providers_for_origin(inconsistent)) == base
    settings.GO_INBOUND_ORIGIN = prod
    assert set(setup_providers_for_origin(dev)) == base


def test_native_setup_probe_cache_shares_provider_readiness_not_project_authority(settings):
    from django.core.cache.backends.locmem import LocMemCache

    from apps.ingress.control_api import _native_setup
    from apps.webhooks.models import Project

    origin = "https://api-dev.hookstride.com"
    settings.GO_INBOUND_ORIGIN = origin
    settings.GO_NATIVE_SOURCE_PREVIEW_PROVIDER = "gitbucket"

    def make_project(*, environment=Project.Environment.PRODUCTION, commissioned=True):
        return SimpleNamespace(
            pk=uuid4(), environment=environment,
            django_admission_epoch=uuid4() if commissioned else None,
        )

    response = SimpleNamespace(status_code=404, headers={
        "X-Hookstride-Data-Plane": "go", "X-Hookstride-Managed-Ingress": "1",
        "X-Hookstride-Native-Setup": "checkout,sumsub,gitbucket,medusa_cloud",
    })
    with (
        patch("apps.ingress.control_api.cache", LocMemCache(f"native-preview-{uuid4()}", {})),
        patch("apps.ingress.control_api._ingress_edge.stream") as stream,
    ):
        stream.return_value.__enter__.return_value = response
        for _ in range(2):
            assert set(_native_setup(make_project(), origin)[1]) == {
                "checkout", "sumsub", "gitbucket",
            }
        assert _native_setup(make_project(commissioned=False), origin) == ("", ())
        testing = make_project(environment=Project.Environment.TESTING)
        assert _native_setup(testing, origin) == ("", ())
        assert stream.call_count == 1
