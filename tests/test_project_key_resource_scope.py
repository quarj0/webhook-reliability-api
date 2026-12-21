"""Project credentials may only act on their authenticated resource scope."""

from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from django.test import SimpleTestCase
from django.urls.resolvers import URLResolver
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.webhooks.authentication import (
    _LEGACY_PROJECT_OPERATIONS,
    ProjectAPIKeyAuthentication,
)
from apps.webhooks.urls import urlpatterns


class ProjectKeyResourceScopeTests(SimpleTestCase):
    def test_valid_scope_binds_project_and_account(self):
        project_id, account_id = uuid4(), uuid4()
        key = Mock(
            scopes=["events:read"],
            project_id=project_id,
            project=SimpleNamespace(account_id=account_id),
            last_used_at=timezone.now(),
        )
        authentication = ProjectAPIKeyAuthentication()
        with patch(
            "apps.webhooks.authentication.get_authorization_header",
            return_value=b"Bearer whrks_" + b"a" * 16 + b"_" + b"b" * 43,
        ), patch("apps.webhooks.authentication.APIKey.objects") as objects:
            objects.select_related.return_value.get.return_value = key

            # Existing project-relative routes and matching explicit bindings.
            for kwargs in ({}, {"project_id": project_id, "account_id": account_id}):
                request = SimpleNamespace(
                    method="GET",
                    resolver_match=SimpleNamespace(view_name="event-detail", kwargs=kwargs),
                )
                _, authenticated = authentication.authenticate(request)
                self.assertIs(authenticated, key)

            # Enforce the ownership contract, regardless of the operation grant.
            for kwargs in ({"project_id": uuid4()}, {"account_id": uuid4()}):
                with self.subTest(kwargs=kwargs), self.assertRaises(PermissionDenied):
                    request = SimpleNamespace(
                        method="GET",
                        resolver_match=SimpleNamespace(view_name="event-detail", kwargs=kwargs),
                    )
                    authentication.authenticate(request)

    def test_full_project_key_does_not_grant_account_administration(self):
        key = Mock(
            scopes=None,
            project_id=uuid4(),
            project=SimpleNamespace(account_id=uuid4()),
            last_used_at=timezone.now(),
        )
        authentication = ProjectAPIKeyAuthentication()
        with patch(
            "apps.webhooks.authentication.get_authorization_header",
            return_value=b"Bearer whrk_fixture_only",
        ), patch("apps.webhooks.authentication.APIKey.objects") as objects:
            objects.select_related.return_value.get.return_value = key

            for route, method in (
                ("event-detail", "GET"),
                ("endpoint-rotate-secret", "POST"),
                ("ingress-reference-registration-key-revoke", "POST"),
                ("event-detail", "OPTIONS"),
            ):
                with self.subTest(route=route, method=method):
                    request = SimpleNamespace(
                        method=method, resolver_match=SimpleNamespace(view_name=route, kwargs={}),
                    )
                    _, authenticated = authentication.authenticate(request)
                    self.assertIs(authenticated, key)

            for route, method in (
                ("control-me", "GET"),
                ("control-mfa-disable", "POST"),
                ("control-project-billing", "POST"),
                ("control-api-keys", "POST"),
                ("future-project-handler", "GET"),
                ("event-detail", "DELETE"),
            ):
                with self.subTest(route=route, method=method), self.assertRaises(PermissionDenied):
                    request = SimpleNamespace(
                        method=method, resolver_match=SimpleNamespace(view_name=route, kwargs={}),
                    )
                    authentication.authenticate(request)

    def test_destination_edit_grant_does_not_imply_delivery_contract_write(self):
        request = SimpleNamespace(
            method="PATCH",
            resolver_match=SimpleNamespace(view_name="destination-delivery-contract", kwargs={}),
        )
        key = Mock(
            scopes=["destinations:write"],
            project_id=uuid4(),
            project=SimpleNamespace(account_id=uuid4()),
            last_used_at=timezone.now(),
        )
        authentication = ProjectAPIKeyAuthentication()
        with patch(
            "apps.webhooks.authentication.get_authorization_header",
            return_value=b"Bearer whrks_" + b"a" * 16 + b"_" + b"b" * 43,
        ), patch("apps.webhooks.authentication.APIKey.objects") as objects:
            objects.select_related.return_value.get.return_value = key
            with self.assertRaises(PermissionDenied):
                authentication.authenticate(request)
            request.resolver_match.view_name = "endpoint-detail"
            _, authenticated = authentication.authenticate(request)
            self.assertIs(authenticated, key)

    def test_allowlist_matches_existing_project_routes_and_methods(self):
        def legacy_methods(patterns):
            for item in patterns:
                if isinstance(item, URLResolver):
                    yield from legacy_methods(item.url_patterns)
                    continue
                view = item.callback.cls
                yield item.name, {
                    method.upper() for method in view.http_method_names
                    if method not in {"head", "options"} and hasattr(view, method)
                }

        self.assertEqual(dict(legacy_methods(urlpatterns)), _LEGACY_PROJECT_OPERATIONS)
