"""Regression coverage for the v2 incoming-source capability response."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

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
    )
    sources = MagicMock()
    sources.select_related.return_value = [source]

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
    ):
        response = IncomingSourcesView().get(
            SimpleNamespace(), project_id=str(project.id)
        )

    assert response.status_code == 200
    assert response.data["go_custom_enabled"] is True
    assert response.data["native_setup_providers"] == []
    assert response.data["shopify_ingest_origin"] == "https://go-dev.example.test"
    assert response.data["ingest_path"] == "/ingest/v2/<source_id>/"
    assert response.data["sources"][0]["runtime"] == "go"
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
