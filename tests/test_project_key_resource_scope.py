"""Project credentials may only act on their authenticated resource scope."""

from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.webhooks.authentication import ProjectAPIKeyAuthentication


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
            return_value=b"Bearer whrk_fixture_only",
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
