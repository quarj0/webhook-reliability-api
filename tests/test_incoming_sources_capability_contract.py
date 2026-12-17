"""Regression coverage for the v2 incoming-source capability response."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.http import QueryDict

from apps.ingress.control_api import IncomingSourcesView


def test_incoming_sources_response_exposes_go_capabilities_to_frontend():
    project = SimpleNamespace(id=uuid4())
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
        patch("apps.ingress.control_api.IncomingSource.objects.filter", return_value=sources),
        patch("apps.ingress.control_api.ingress_capacity", return_value={"limit": 5}),
        patch("apps.ingress.control_api.advanced_route_available", return_value=False),
        patch(
            "apps.ingress.control_api.source_volume_24h",
            return_value={str(source.pk): 7},
        ) as volume,
    ):
        response = IncomingSourcesView().get(
            SimpleNamespace(query_params=QueryDict()), project_id=str(project.id)
        )

    volume.assert_called_once_with(project, [source])
    assert response.status_code == 200
    assert response.data["go_custom_enabled"] is True
    assert response.data["shopify_ingest_origin"] == "https://go-dev.example.test"
    assert response.data["ingest_path"] == "/ingest/v2/<source_id>/"
    assert response.data["count"] == 1
    assert response.data["sources"][0]["connected_destinations"] == 2
    assert response.data["sources"][0]["runtime"] == "go"
    assert response.data["sources"][0]["accepted_24h"] == 7
    assert response.data["sources"][0]["ingest_origin"] == "https://go-dev.example.test"
