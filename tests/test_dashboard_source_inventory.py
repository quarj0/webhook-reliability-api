"""Source inventory pagination and cross-project connection scope."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.ingress.models import (
    EventRoute,
    IncomingSource,
    ReferenceBinding,
    ReferenceRegistrationKey,
    new_source_secret,
)
from apps.webhooks.models import Account, Endpoint, Project


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
)
class DashboardSourceInventoryTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="source-reader@example.com")
        account = Account.objects.create(name="Workspace", slug="source-inventory")
        other = Account.objects.create(name="Other", slug="foreign-inventory")
        AccountMembership.objects.create(
            account=account, user=self.user, role=AccountMembership.Role.VIEWER,
        )
        self.project = Project.objects.create(account=account, name="Main", slug="main")
        self.sibling = Project.objects.create(account=account, name="Sibling", slug="sibling")
        self.foreign = Project.objects.create(account=other, name="Other", slug="other")
        self.alpha = self.make_source(self.project, "Alpha")
        self.beta = self.make_source(self.project, "beta", provider="github", active=False)
        self.gamma = self.make_source(self.project, "Gamma")
        self.sibling_source = self.make_source(self.sibling, "Alpha sibling")
        self.foreign_source = self.make_source(self.foreign, "Alpha foreign")
        self.receiver = self.make_endpoint(self.project, "Receiver")
        self.second = self.make_endpoint(self.project, "Second")
        self.disabled = self.make_endpoint(self.project, "Disabled", active=False)
        self.foreign_receiver = self.make_endpoint(self.foreign, "Foreign")
        self.sibling_receiver = self.make_endpoint(self.sibling, "Sibling")
        EventRoute.objects.create(source=self.alpha, endpoint=self.receiver, event_pattern="*")
        EventRoute.objects.create(
            source=self.alpha, endpoint=self.receiver, event_pattern="booking.created",
        )
        EventRoute.objects.create(source=self.alpha, endpoint=self.second, event_pattern="*")
        EventRoute.objects.create(source=self.alpha, endpoint=self.disabled, event_pattern="*")
        EventRoute.objects.create(
            source=self.gamma, endpoint=self.receiver, event_pattern="*", is_active=False,
        )
        # Simulate a corrupt import that bypassed the model/API's ownership validation.
        EventRoute.objects.bulk_create([
            EventRoute(source=self.gamma, endpoint=self.foreign_receiver),
            EventRoute(source=self.gamma, endpoint=self.sibling_receiver),
        ])
        _, raw = ControlToken.issue(
            user=self.user, name="Test session", expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")

    def make_source(self, project, name, provider="custom", active=True):
        return IncomingSource.objects.create(
            project=project, name=name, provider=provider,
            signing_secret=new_source_secret(), is_active=active,
        )

    def make_endpoint(self, project, name, active=True):
        return Endpoint.objects.create(
            project=project, name=name, url="https://example.com/webhook", is_active=active,
        )

    def path(self, suffix="sources/", project=None):
        return f"/control/v2/projects/{project or self.project.pk}/incoming/{suffix}"

    def test_legacy_inventory_and_distinct_scoped_destination_counts(self):
        response = self.client.get(self.path())
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["count"], 3)
        self.assertIsNone(response.data["limit"])
        rows = {row["id"]: row for row in response.data["sources"]}
        self.assertEqual(set(rows), {str(self.alpha.pk), str(self.beta.pk), str(self.gamma.pk)})
        self.assertEqual(rows[str(self.alpha.pk)]["connected_destinations"], 2)
        self.assertEqual(rows[str(self.alpha.pk)]["accepted_24h"], 0)
        self.assertEqual(rows[str(self.gamma.pk)]["connected_destinations"], 0)
        self.assertNotIn("signing_secret", rows[str(self.alpha.pk)])
        self.assertEqual(rows[str(self.alpha.pk)]["verification_scheme"], "timestamp_hmac_sha256")
        self.assertIs(rows[str(self.alpha.pk)]["deduplication_enabled"], True)
        self.assertEqual(rows[str(self.beta.pk)]["verification_scheme"], "hmac_sha256")
        # Paused is a lifecycle state, not a change to the configured verifier.
        self.assertIs(rows[str(self.beta.pk)]["deduplication_enabled"], True)
        self.assertFalse(rows[str(self.beta.pk)]["is_active"])

    def test_filters_apply_before_count_and_pagination(self):
        first = self.client.get(self.path(), {"sort": "name", "limit": 1, "offset": 0})
        second = self.client.get(self.path(), {"sort": "name", "limit": 1, "offset": 1})
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(first.data["count"], 3)
        self.assertEqual(second.data["count"], 3)
        self.assertEqual(first.data["sources"][0]["id"], str(self.alpha.pk))
        self.assertEqual(second.data["sources"][0]["id"], str(self.beta.pk))
        filtered = self.client.get(self.path(), {
            "q": "BETA", "provider": "github", "status": "paused", "sort": "routes",
            "limit": 1, "offset": 0,
        })
        self.assertEqual(filtered.status_code, 200, filtered.data)
        self.assertEqual(filtered.data["count"], 1)
        self.assertEqual(filtered.data["sources"][0]["id"], str(self.beta.pk))
        ranked = self.client.get(self.path(), {"sort": "routes", "limit": 1})
        self.assertEqual(ranked.data["sources"][0]["id"], str(self.alpha.pk))
        empty = self.client.get(self.path(), {"limit": 1, "offset": 10})
        self.assertEqual(empty.data["count"], 3)
        self.assertEqual(empty.data["sources"], [])


    def test_volume_ranking_applies_to_entire_filtered_inventory_before_pagination(self):
        expected = {
            str(self.alpha.pk): 0, str(self.beta.pk): 19, str(self.gamma.pk): None,
        }

        def observed(project, sources, *, window_end):
            self.assertEqual(project.pk, self.project.pk)
            self.assertIsNotNone(window_end)
            self.assertEqual({str(source.pk) for source in sources}, set(expected))
            return expected

        with patch("apps.ingress.control_api.source_volume_24h", side_effect=observed):
            first = self.client.get(self.path(), {"sort": "volume", "limit": 1})
            second = self.client.get(self.path(), {"sort": "volume", "limit": 1, "offset": 1})
            third = self.client.get(self.path(), {"sort": "volume", "limit": 1, "offset": 2})
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(first.data["sources"][0]["id"], str(self.beta.pk))
        self.assertEqual(first.data["sources"][0]["accepted_24h"], 19)
        self.assertEqual(second.data["sources"][0]["id"], str(self.alpha.pk))
        self.assertEqual(second.data["sources"][0]["accepted_24h"], 0)
        self.assertEqual(third.data["sources"][0]["id"], str(self.gamma.pk))
        self.assertIsNone(third.data["sources"][0]["accepted_24h"])
        for response in (first, second, third):
            self.assertEqual(response.data["count"], 3)
            self.assertFalse(response.data["volume_complete"])
            self.assertIn("volume_as_of", response.data)

        def filtered_volume(project, sources, *, window_end):
            self.assertEqual(project.pk, self.project.pk)
            self.assertEqual([source.pk for source in sources], [self.beta.pk])
            return {str(self.beta.pk): 19}

        with patch("apps.ingress.control_api.source_volume_24h", side_effect=filtered_volume):
            filtered = self.client.get(self.path(), {
                "sort": "volume", "status": "paused", "limit": 1,
            })
        self.assertEqual(filtered.data["count"], 1)
        self.assertTrue(filtered.data["volume_complete"])

    def test_source_identifier_search_cannot_escape_project(self):
        for source, count in ((self.alpha, 1), (self.sibling_source, 0), (self.foreign_source, 0)):
            for q in (str(source.pk), f"https://example.com/ingest/v2/{source.pk}/"):
                response = self.client.get(self.path(), {"q": q, "limit": 10})
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data["count"], count)
        response = self.client.get(self.path(project=self.foreign.pk))
        self.assertEqual(response.status_code, 404)

    def test_invalid_and_duplicate_query_fields_rejected(self):
        for query in (
            "provider=unsupported", "status=unknown", "sort=unsupported", "limit=0", "limit=101",
            "offset=-1", "offset=1", "limit=1&limit=2", "q=" + "x" * 301,
        ):
            with self.subTest(query=query):
                response = self.client.get(self.path() + "?" + query)
                self.assertEqual(response.status_code, 400, response.data)

    def test_related_inventories_do_not_expose_cross_project_edges(self):
        own_route_ids = set(EventRoute.objects.filter(
            source__project=self.project, endpoint__project=self.project,
        ).values_list("pk", flat=True))
        routes = self.client.get(self.path("routes/"))
        self.assertEqual(routes.status_code, 200, routes.data)
        self.assertEqual({row["id"] for row in routes.data["routes"]}, set(map(str, own_route_ids)))
        ReferenceBinding.objects.bulk_create([
            ReferenceBinding(source=self.alpha, endpoint=self.receiver, reference="own"),
            ReferenceBinding(
                source=self.alpha, endpoint=self.foreign_receiver, reference="foreign",
            ),
        ])
        now = timezone.now()
        ReferenceRegistrationKey.objects.bulk_create([
            ReferenceRegistrationKey(
                source=self.alpha, endpoint=endpoint, name=name, prefix=prefix,
                key_hash=prefix * 4, last_four="test", expires_at=now + timedelta(days=1),
            )
            for endpoint, name, prefix in (
                (self.receiver, "own", "0123456789abcdef"),
                (self.foreign_receiver, "foreign", "abcdef0123456789"),
            )
        ])
        bindings = self.client.get(self.path("bindings/"))
        self.assertEqual(bindings.status_code, 200, bindings.data)
        self.assertEqual([row["reference"] for row in bindings.data["bindings"]], ["own"])
        keys = self.client.get(self.path("registration-keys/"))
        self.assertEqual(keys.status_code, 200, keys.data)
        self.assertEqual([row["name"] for row in keys.data["keys"]], ["own"])
        self.assertNotIn("key_hash", keys.data["keys"][0])
