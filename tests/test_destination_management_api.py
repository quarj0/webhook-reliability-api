"""Destination edit/delete safeguards for the authenticated control plane."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.plan_policy import RESOURCE_LIMITS
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.ingress.models import EndpointDeliveryContract
from apps.webhooks.models import Account, Endpoint, Event, Project
from apps.webhooks.serializers import EndpointSerializer
from tests.project_fixtures import grant_test_team


class DestinationManagementAPITests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.owner = users.objects.create_user(
            username="owner@example.com", email="owner@example.com"
        )
        self.viewer = users.objects.create_user(
            username="viewer@example.com", email="viewer@example.com"
        )
        account = Account.objects.create(name="Example", slug="example-destination-api")
        second = Account.objects.create(name="Other", slug="other-destination-api")
        self.project = Project.objects.create(
            account=account, name="Production", slug="production"
        )
        self.staging = Project.objects.create(
            account=account, name="Staging", slug="staging"
        )
        self.foreign = Project.objects.create(
            account=second, name="Other project", slug="production"
        )
        AccountMembership.objects.create(
            account=account, user=self.owner, role=AccountMembership.Role.OWNER
        )
        AccountMembership.objects.create(
            account=account, user=self.viewer, role=AccountMembership.Role.VIEWER
        )
        UserMFA.objects.create(
            user=self.owner, encrypted_secret="test-only", confirmed_at=timezone.now()
        )
        self.destination = Endpoint.objects.create(
            project=self.project,
            name="Lodvex",
            url="https://lodvex.voteeasy.com/api/webhook/hookstride",
        )
        self.client = APIClient()
        self.authenticate(self.owner)

    def test_polling_destination_requires_real_capability_and_preserves_http_boundaries(self):
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        path = f"/control/v2/projects/{self.project.pk}/destinations/"
        body = {"name": "Internal ERP", "transport": "polling"}
        self.assertEqual(self.client.post(path, body, format="json").status_code, 503)
        with patch(
            "apps.destinations.polling_destinations.PollingControlStore.project_capability",
            return_value=1,
        ):
            self.assertEqual(
                self.client.get(path).headers["X-Hookstride-Polling-Consumer-Group-Limit"], "1",
            )
            for invalid in ({"url": "https://example.com"}, {"signing_protocol": "hookstride_hmac"},
                            {"auto_replay_enabled": True}, {"delivery_contract": {}}):
                self.assertEqual(
                    self.client.post(path, {**body, **invalid}, format="json").status_code, 400,
                )
            response = self.client.post(path, body, format="json")
            self.assertEqual(response.status_code, 201, response.data)
            self.assertNotIn("signing_secret", response.data)
            endpoint = response.data["destination"]
            self.assertEqual(endpoint["transport"], "polling")
            self.assertEqual(endpoint["url"], "")
            self.assertIsNone(endpoint["signing_protocol"])
            self.assertFalse(endpoint["auto_replay_available"])
            detail = f"{path}{endpoint['id']}/"
            self.assertEqual(self.client.post(detail + "rotate-secret/", {}).status_code, 404)
            for update, expected in (
                ({"transport": "http"}, 400), ({"url": "https://example.com"}, 400),
                ({"is_active": False}, 200), ({"is_active": True}, 200),
            ):
                self.assertEqual(self.client.patch(detail, update, format="json").status_code,
                                 expected)
            self.assertEqual(self.client.delete(detail).status_code, 409)
            legacy = path.replace("/control/v2/", "/control/v1/")
            self.assertEqual(self.client.post(legacy, body, format="json").status_code, 404)
            self.authenticate(self.viewer)
            self.assertEqual(self.client.post(path, body, format="json").status_code, 403)
            self.assertNotIn("X-Hookstride-Polling-Consumer-Group-Limit",
                             self.client.get(path).headers)
            self.authenticate(self.owner)
            foreign = f"/control/v2/projects/{self.foreign.pk}/destinations/"
            self.assertEqual(self.client.post(foreign, body, format="json").status_code, 404)

    @override_settings(
        WEBHOOK_INGRESS_ENABLED=True, GO_DELIVERY_PROJECT_ID="", GO_DASHBOARD_PROJECT_ID="",
    )
    def test_payload_preview_matches_renderer_without_creating_delivery(self):
        grant_test_team(self.project.account, self.project)
        from types import SimpleNamespace

        from apps.destinations.payload_preview import PREVIEW_ID, PREVIEW_TIME
        from apps.ingress.delivery_contracts import render_body

        url = f"/control/v1/projects/{self.project.pk}/delivery-preview/"
        sample = {
            "payload_format": "mapped",
            "field_map": {
                "id": "event.id", "state": "payload.status", "fallback": {"const": "test"},
            },
            "event_type": "order.completed",
            "payload": {"status": "paid", "private": "synthetic"},
        }
        count = Event.objects.count()
        contracts = EndpointDeliveryContract.objects.count()
        capability = self.client.get(url)
        self.assertEqual(capability.status_code, 200)
        self.assertEqual(capability.data, {"available": True})
        result = self.client.post(url, sample, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        event = SimpleNamespace(
            id=PREVIEW_ID, created_at=PREVIEW_TIME,
            event_type=sample["event_type"], payload=sample["payload"],
        )
        expected = render_body(event, "mapped", sample["field_map"])
        self.assertEqual(result.data["body"].encode(), expected)
        self.assertEqual(result.data["bytes"], len(expected))
        self.assertNotIn("synthetic", result.data["body"])
        self.assertEqual(Event.objects.count(), count)
        self.assertEqual(EndpointDeliveryContract.objects.count(), contracts)
        for invalid, status in (
            ({**sample, "credential": "never accepted"}, 400),
            ({**sample, "payload": {"data": "x" * 17000}}, 400),
            ({**sample, "payload": {"data": "x" * 25000}}, 413),
            ({**sample, "field_map": {"constructor": "payload.status"}}, 400),
        ):
            self.assertEqual(self.client.post(url, invalid, format="json").status_code, status)
        foreign_url = f"/control/v1/projects/{self.foreign.pk}/delivery-preview/"
        self.assertEqual(self.client.post(foreign_url, sample, format="json").status_code, 404)
        self.assertEqual(self.client.get(foreign_url).status_code, 404)
        with self.settings(GO_DELIVERY_PROJECT_ID=str(self.project.pk)):
            self.assertEqual(self.client.post(url, sample, format="json").status_code, 404)
            self.assertEqual(self.client.get(url).status_code, 404)
        self.authenticate(self.viewer)
        self.assertEqual(self.client.post(url, sample, format="json").status_code, 403)
        self.assertEqual(self.client.get(url).status_code, 403)

    @override_settings(
        WEBHOOK_INGRESS_ENABLED=True,
        GO_PAYLOAD_CONTRACTS_ENABLED=True,
        GO_DASHBOARD_ORIGIN="http://hookstride-go-dashboard:8088",
        GO_DASHBOARD_READ_TOKEN="whdr_" + "a" * 64,
    )
    def test_go_preview_uses_private_project_scoped_renderer(self):
        grant_test_team(self.project.account, self.project)
        import httpx

        from apps.destinations.payload_preview import PREVIEW_ID, PREVIEW_TIME

        url = f"/control/v1/projects/{self.project.pk}/delivery-preview/"
        sample = {
            "payload_format": "raw",
            "field_map": {},
            "event_type": "order.completed",
            "payload": {"status": "paid"},
        }
        calls = []

        def renderer(request):
            calls.append(request.method)
            self.assertEqual(request.url.path, "/internal/v2/destination-tools/payload-preview/")
            self.assertEqual(request.headers["X-Hookstride-Project"], str(self.project.pk))
            self.assertEqual(request.headers["Authorization"], "Bearer whdr_" + "a" * 64)
            headers = {
                "X-Hookstride-Data-Plane": "go", "X-Hookstride-Private-Destination-Tools-V2": "1",
            }
            if request.method == "GET":
                return httpx.Response(200, json={"available": True}, headers=headers)
            return httpx.Response(200, json={
                "body": '{"status":"go-rendered"}',
                "bytes": 24,
                "payload_format": "raw",
                "sample_event_id": str(PREVIEW_ID),
                "sample_created_at": PREVIEW_TIME.isoformat(),
            }, headers=headers)

        with self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)), httpx.Client(
            transport=httpx.MockTransport(renderer),
        ) as private_client, patch(
            "apps.destinations.payload_preview._GO_PREVIEW_CLIENT", private_client,
        ):
            self.assertEqual(self.client.get(url).status_code, 200)
            count = Event.objects.count()
            response = self.client.post(url, sample, format="json")
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["body"], '{"status":"go-rendered"}')
            self.assertEqual(Event.objects.count(), count)
            with self.settings(GO_PAYLOAD_CONTRACTS_ENABLED=False):
                self.assertEqual(self.client.get(url).status_code, 404)
            self.authenticate(self.viewer)
            self.assertEqual(self.client.post(url, sample, format="json").status_code, 403)
        self.assertEqual(calls, ["GET", "POST"])

    def test_go_preview_forwarding_preserves_sample_decimal_lexemes(self):
        import json

        from apps.destinations.payload_preview import _go_preview_request

        raw = (
            b'{ "payload_format":"mapped", "field_map":{"value":{"const":1e2}},'
            b'"payload":{"first":"ignored"}, "event_type":"order.completed",'
            b'"payload":{"amount":0.1234567890123456789, "other":"payload"} }'
        )
        forwarded = _go_preview_request(json.loads(raw), raw)
        self.assertIn(b'"amount":0.1234567890123456789', forwarded)
        self.assertIn(b'"const":100.0', forwarded)
        self.assertNotIn(b'"ignored"', forwarded)
        self.assertEqual(json.loads(forwarded), json.loads(raw))

    def authenticate(self, user):
        _, token = ControlToken.issue(
            user=user,
            name="Tests",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=user == self.owner,
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def endpoint_url(self, project=None, endpoint=None):
        return (
            f"/control/v1/projects/{project or self.project.pk}/destinations/"
            f"{endpoint or self.destination.pk}/"
        )

    @override_settings(HOOKSTRIDE_FREE_ACTIVE_DESTINATION_LIMIT=1)
    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    @patch("apps.destinations.api_views.require_reachable_destination")
    def test_active_capacity_rejects_creation_and_resume_but_allows_pause(
        self, reachable, validate,
    ):
        url = f"/control/v1/projects/{self.project.pk}/destinations/"
        payload = {"name": "Second", "url": "https://receiver.example.org/hook"}
        listing = self.client.get(url)
        self.assertEqual(listing["X-Hookstride-Active-Destination-Count"], "1")
        self.assertEqual(listing["X-Hookstride-Active-Destination-Limit"], "1")
        self.assertEqual(self.client.post(url, payload, format="json").status_code, 403)
        paused = self.client.post(url, {**payload, "is_active": False}, format="json")
        self.assertEqual(paused.status_code, 201, paused.data)
        second = paused.data["destination"]["id"]
        self.assertEqual(self.client.patch(
            self.endpoint_url(endpoint=second), {"is_active": True}, format="json",
        ).status_code, 403)
        self.assertEqual(self.client.patch(
            self.endpoint_url(), {"name": "Still editable"}, format="json",
        ).status_code, 200)
        self.assertEqual(self.client.patch(
            self.endpoint_url(), {"is_active": False}, format="json",
        ).status_code, 200)
        self.assertEqual(self.client.patch(
            self.endpoint_url(endpoint=second), {"is_active": True}, format="json",
        ).status_code, 200)
        self.assertEqual(self.client.get(url)["X-Hookstride-Active-Destination-Count"], "1")
        other_url = f"/control/v1/projects/{self.staging.pk}/destinations/"
        self.assertEqual(self.client.post(other_url, payload, format="json").status_code, 201)

    def test_destination_list_reports_plan_capacity_without_deployment_override(self):
        response = self.client.get(f"/control/v1/projects/{self.project.pk}/destinations/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["X-Hookstride-Active-Destination-Limit"],
            str(RESOURCE_LIMITS["free"]["active_destinations"]),
        )
        self.assertEqual(response["X-Hookstride-Active-Destination-Count"], "1")

    @override_settings(
        HOOKSTRIDE_FREE_ACTIVE_DESTINATION_LIMIT=None,
        HOOKSTRIDE_TEAM_ACTIVE_DESTINATION_LIMIT=None,
        HOOKSTRIDE_FLEX_ACTIVE_DESTINATION_LIMIT=None,
    )
    def test_stale_status_update_preserves_rotated_secret_and_url(self):
        stale = Endpoint.objects.get(pk=self.destination.pk)
        current = Endpoint.objects.get(pk=self.destination.pk)
        old_secret = current.signing_secret
        current.signing_secret = "new-fixture-secret-after-rotation"
        current.url = "https://receiver.example.org/new"
        current.save(update_fields=["signing_secret", "url", "updated_at"])

        serializer = EndpointSerializer(stale, data={"is_active": False}, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()

        current.refresh_from_db()
        self.assertFalse(current.is_active)
        self.assertNotEqual(current.signing_secret, old_secret)
        self.assertEqual(current.signing_secret, "new-fixture-secret-after-rotation")
        self.assertEqual(current.url, "https://receiver.example.org/new")

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_can_edit_name_and_https_url_without_rotating_secret(self, validate):
        secret = self.destination.signing_secret
        response = self.client.patch(
            self.endpoint_url(),
            {"name": "Updated Lodvex", "url": "https://receiver.example.org/webhook"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.destination.refresh_from_db()
        self.assertEqual(self.destination.name, "Updated Lodvex")
        self.assertEqual(self.destination.url, "https://receiver.example.org/webhook")
        self.assertEqual(self.destination.signing_secret, secret)
        self.assertNotIn("signing_secret", response.data)
        validate.assert_called_once()

    def test_invalid_url_and_read_only_fields_cannot_be_used_for_update(self):
        original = self.destination.url
        result = self.client.patch(
            self.endpoint_url(), {"url": "http://127.0.0.1/internal"}, format="json"
        )
        self.assertEqual(result.status_code, 400, result.data)
        ignored = self.client.patch(
            self.endpoint_url(),
            {"signing_secret": "attacker-chosen-value", "project": str(self.staging.pk)},
            format="json",
        )
        self.assertEqual(ignored.status_code, 200, ignored.data)
        self.destination.refresh_from_db()
        self.assertEqual(self.destination.url, original)
        self.assertNotEqual(self.destination.signing_secret, "attacker-chosen-value")
        self.assertEqual(self.destination.project_id, self.project.pk)

    def test_unused_destination_can_be_deleted(self):
        result = self.client.delete(self.endpoint_url())
        self.assertEqual(result.status_code, 204, result.data)
        self.assertFalse(Endpoint.objects.filter(pk=self.destination.pk).exists())

    def test_destination_with_delivery_history_must_be_paused_instead(self):
        event = Event.objects.create(
            endpoint=self.destination, event_type="webhook.test", payload={}
        )
        result = self.client.delete(self.endpoint_url())
        self.assertEqual(result.status_code, 409, result.data)
        self.assertIn("Pause it instead", result.data["detail"])
        self.assertTrue(Endpoint.objects.filter(pk=self.destination.pk).exists())
        self.assertTrue(Event.objects.filter(pk=event.pk).exists())

    def test_cannot_edit_or_delete_destinations_in_other_projects(self):
        for project in (self.staging, self.foreign):
            edit = self.client.patch(
                self.endpoint_url(project=project.pk),
                {"name": "Wrong project"},
                format="json",
            )
            delete = self.client.delete(self.endpoint_url(project=project.pk))
            self.assertEqual(edit.status_code, 404)
            self.assertEqual(delete.status_code, 404)
        self.destination.refresh_from_db()
        self.assertEqual(self.destination.name, "Lodvex")

    def test_viewer_cannot_edit_or_delete(self):
        self.authenticate(self.viewer)
        patch = self.client.patch(
            self.endpoint_url(), {"name": "Viewer update"}, format="json"
        )
        delete = self.client.delete(self.endpoint_url())
        self.assertEqual(patch.status_code, 403)
        self.assertEqual(delete.status_code, 403)
        self.assertTrue(Endpoint.objects.filter(pk=self.destination.pk).exists())

    def test_recovery_health_is_project_scoped_and_pause_takes_precedence(self):
        grant_test_team(self.project.account, self.project)
        snapshot = {
            "project": str(self.project.pk), "destination": str(self.destination.pk),
            "active": True, "circuit_state": "open", "queued_count": 10000,
            "queued_count_capped": True, "observed_at": "2026-11-29T00:00:00Z",
            "circuit_open_until": "2026-11-29T00:05:00Z", "probe_until": None,
            "dispatch_blocked_until": None,
            "earliest_queue_availability_at": "2026-11-29T00:02:00Z",
            "consecutive_failures": 5, "dispatch_concurrency": 1,
            "secret": "must-not-be-returned",
        }
        self.destination.is_active = False
        self.destination.save(update_fields=["is_active"])
        with (
            self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)),
            patch("apps.events.go_history._read", return_value=snapshot) as read,
        ):
            self.authenticate(self.viewer)
            response = self.client.get(self.endpoint_url() + "health/")
            self.assertEqual(response.status_code, 200, response.data)
            self.assertFalse(response.data["active"])
            self.assertTrue(response.data["queued_count_capped"])
            self.assertNotIn("secret", response.data)
            self.assertEqual(response["Cache-Control"], "no-store")
            read.assert_called_once()
            for project in (self.staging, self.foreign):
                wrong = self.client.get(self.endpoint_url(project=project.pk) + "health/")
                self.assertEqual(wrong.status_code, 404)
            read.assert_called_once()
            snapshot["destination"] = str(self.staging.pk)
            wrong = self.client.get(self.endpoint_url() + "health/")
            self.assertEqual(wrong.status_code, 503)
            snapshot["destination"] = str(self.destination.pk)
            snapshot["queued_count"] = True
            malformed = self.client.get(self.endpoint_url() + "health/")
            self.assertEqual(malformed.status_code, 503)
        with (
            self.settings(GO_DASHBOARD_PROJECT_ID=""),
            patch("apps.events.go_history._read") as read,
        ):
            self.assertEqual(self.client.get(self.endpoint_url() + "health/").status_code, 404)
            read.assert_not_called()


    def test_recovery_health_rejects_inconsistent_or_malformed_observations(self):
        from apps.destinations.recovery_health import validate_snapshot
        from apps.events.go_history import GoHistoryUnavailable

        snapshot = {
            "project": str(self.project.pk), "destination": str(self.destination.pk),
            "active": True, "circuit_state": "open", "queued_count": 10000,
            "queued_count_capped": True, "observed_at": "2026-11-29T00:00:00Z",
            "circuit_open_until": "2026-11-29T00:05:00Z", "probe_until": None,
            "dispatch_blocked_until": None,
            "earliest_queue_availability_at": "2026-11-29T00:02:00Z",
            "consecutive_failures": 5, "dispatch_concurrency": 1,
        }
        validated = validate_snapshot(snapshot, self.project.pk, self.destination.pk)
        self.assertEqual({key: validated[key] for key in snapshot}, snapshot)
        self.assertIsNotNone(validated["served_at"])
        self.assertGreater(validated["observation_age_ms"], 0)
        for field, value in (
            ("circuit_state", []),
            ("queued_count", 10001),
            ("dispatch_concurrency", 9),
            ("observed_at", "2026-11-29T01:00:00"),
            ("probe_until", "invalid"),
            ("queued_count_capped", "true"),
            ("earliest_queue_availability_at", None),
        ):
            with (
                self.subTest(field=field, value=value),
                self.assertRaises(GoHistoryUnavailable),
            ):
                validate_snapshot(
                    {**snapshot, field: value}, self.project.pk, self.destination.pk
                )

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    @patch("apps.destinations.api_views.require_reachable_destination")
    def test_standard_webhooks_is_opt_in_scoped_and_rotation_preserves_protocol(
        self, reachable, validate,
    ):
        from uuid import uuid4

        from apps.webhooks.standard_webhooks import decode_secret, signing_headers

        grant_test_team(self.project.account, self.project)
        url = f"/control/v1/projects/{self.project.pk}/destinations/"
        payload = {"name": "Standard Receiver", "url": "https://receiver.example.org/hook",
                   "signing_protocol": "standard_webhooks"}
        self.assertNotIn("X-Hookstride-Standard-Webhooks", self.client.get(url))
        self.assertEqual(self.client.post(url, payload, format="json").status_code, 400)
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        self.authenticate(self.viewer)
        self.assertEqual(self.client.post(url, payload, format="json").status_code, 403)
        self.authenticate(self.owner)
        self.assertEqual(self.client.get(url)["X-Hookstride-Standard-Webhooks"], "1")
        result = self.client.post(url, payload, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result.data["destination"]["signing_protocol"], "standard_webhooks")
        secret = result.data["signing_secret"]
        self.assertEqual(len(decode_secret(secret)), 32)
        endpoint_id = result.data["destination"]["id"]
        path = self.endpoint_url(endpoint=endpoint_id)
        self.assertNotIn(secret, self.client.get(path).content.decode())
        self.assertEqual(self.client.patch(
            path, {"signing_protocol": "hookstride_hmac"}, format="json",
        ).status_code, 400)
        self.assertEqual(self.client.post(
            self.endpoint_url(project=self.staging.pk, endpoint=endpoint_id) + "rotate-secret/",
        ).status_code, 404)
        rotated = self.client.post(path + "rotate-secret/")
        self.assertEqual(rotated.status_code, 200, rotated.data)
        updated = rotated.data["signing_secret"]
        self.assertNotEqual(secret, updated)
        self.assertEqual(len(decode_secret(updated)), 32)
        self.assertEqual(Endpoint.objects.get(pk=endpoint_id).signing_protocol, "standard_webhooks")
        self.assertEqual(self.destination.signing_protocol, "hookstride_hmac")
        self.assertEqual(signing_headers(
            "whsec_AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=",
            "msg_fixture", "1766100000", b'{"type":"fixture.event"}',
        )["Webhook-Signature"], "v1,sey2ofFdmLY0wWhUrpEFTUwQMI58yoNW6upGxxHrhgY=")


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
)
class AtomicDestinationCreationTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Atomic", slug="atomic-receiver")
        self.project = Project.objects.create(account=account, name="Atomic", slug="atomic")
        self.owner = get_user_model().objects.create_user(
            username="atomic-owner@example.test", email="atomic-owner@example.test",
        )
        AccountMembership.objects.create(
            account=account, user=self.owner, role=AccountMembership.Role.OWNER,
        )
        UserMFA.objects.create(
            user=self.owner, encrypted_secret="fixture-only", confirmed_at=timezone.now(),
        )
        _, token = ControlToken.issue(
            user=self.owner, name="Atomic", expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.url = f"/control/v1/projects/{self.project.pk}/destinations/"
        self.payload = {
            "name": "Configured receiver", "url": "https://example.org/webhook",
            "delivery_contract": {
                "payload_format": "mapped", "field_map": {"id": "event.id"},
                "auth_mode": "bearer", "credential": "fixture-private-token",
            },
        }

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_create_contract_and_receiver_together_without_echoing_credential(self, validate):
        grant_test_team(self.project.account, self.project)
        response = self.client.post(self.url, self.payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        endpoint = Endpoint.objects.get(project=self.project)
        contract = EndpointDeliveryContract.objects.get(endpoint=endpoint)
        self.assertEqual(contract.get_credential(), "fixture-private-token")
        self.assertTrue(contract.credential_ciphertext.startswith("enc:v1:"))
        self.assertEqual(response.data["signing_secret"], endpoint.signing_secret)
        self.assertEqual(response.data["delivery_contract"]["payload_format"], "mapped")
        self.assertTrue(response.data["delivery_contract"]["credential_configured"])
        self.assertNotIn("fixture-private-token", str(response.data))
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertNotIn("signing_secret", self.client.get(self.url).data["results"][0])

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_invalid_contract_never_creates_receiver(self, validate):
        for contract in (
            {"auth_mode": "bearer"},
            {"payload_format": "mapped", "field_map": {}},
            {"auth_mode": "signed", "credential": "unused"},
            {"payload_format": "raw", "field_map": {"id": "event.id"}},
        ):
            result = self.client.post(
                self.url, {**self.payload, "delivery_contract": contract}, format="json",
            )
            self.assertEqual(result.status_code, 400)
            self.assertFalse(Endpoint.objects.filter(project=self.project).exists())

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_contract_storage_failure_rolls_back_endpoint(self, validate):
        grant_test_team(self.project.account, self.project)
        with (
            patch.object(EndpointDeliveryContract, "save", side_effect=RuntimeError("fixture")),
            self.assertRaises(RuntimeError),
        ):
            self.client.post(self.url, self.payload, format="json")
        self.assertFalse(Endpoint.objects.filter(project=self.project).exists())

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_unsupported_runtime_does_not_silently_create_default_receiver(self, validate):
        grant_test_team(self.project.account, self.project)
        with self.settings(WEBHOOK_INGRESS_ENABLED=False):
            result = self.client.post(self.url, self.payload, format="json")
            self.assertEqual(result.status_code, 400)
        with (
            self.settings(GO_PAYLOAD_CONTRACTS_ENABLED=False),
            patch("apps.destinations.capabilities.uses_go_history", return_value=True),
        ):
            result = self.client.post(self.url, self.payload, format="json")
            self.assertEqual(result.status_code, 400)
        self.assertFalse(Endpoint.objects.filter(project=self.project).exists())

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_distinct_go_delivery_project_rejects_atomic_contract(self, validate):
        with self.settings(
            GO_DELIVERY_PROJECT_ID=str(self.project.pk),
            GO_DASHBOARD_PROJECT_ID=str(Account.objects.get(pk=self.project.account_id).pk),
        ):
            from apps.destinations.capabilities import atomic_destination_contract_available

            self.assertFalse(atomic_destination_contract_available(self.project))
            result = self.client.post(self.url, self.payload, format="json")
            self.assertEqual(result.status_code, 400, result.data)
            self.assertFalse(Endpoint.objects.filter(project=self.project).exists())
            self.assertFalse(EndpointDeliveryContract.objects.filter(endpoint__project=self.project).exists())

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_legacy_create_unchanged_when_contract_not_requested(self, validate):
        data = {key: value for key, value in self.payload.items() if key != "delivery_contract"}
        with self.settings(WEBHOOK_INGRESS_ENABLED=False):
            result = self.client.post(self.url, data, format="json")
        self.assertEqual(result.status_code, 201)
        self.assertNotIn("delivery_contract", result.data)
        self.assertFalse(EndpointDeliveryContract.objects.exists())
