"""Security and correctness regression coverage for customer activity logs."""

import json
from datetime import timedelta
from unittest.mock import Mock, patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import path
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.webhooks.log_redaction import (
    OMITTED,
    REDACTED,
    safe_body,
    safe_headers,
    safe_text,
    safe_url,
    safe_value,
)
from apps.webhooks.models import (
    Account,
    APIKey,
    DeliveryAttempt,
    Endpoint,
    Event,
    Project,
)
from apps.webhooks.tasks import deliver_event

urlpatterns = [path("admin/", admin.site.urls)]


class LogRedactionTests(TestCase):
    def test_nested_payload_redacts_secrets_and_identifying_fields(self):
        data = {
            "order_id": "ord_123",
            "accessToken": "dont-log",
            "credentials": {
                "password": "dont-log",
                "items": [{"email": "private@x.com"}],
            },
            "status": "approved",
        }
        result = safe_value(data)
        self.assertEqual(result["order_id"], "ord_123")
        self.assertEqual(result["status"], "approved")
        self.assertEqual(result["accessToken"], REDACTED)
        self.assertEqual(result["credentials"]["password"], REDACTED)
        self.assertEqual(result["credentials"]["items"][0]["email"], REDACTED)
        self.assertNotIn("dont-log", json.dumps(result))

    def test_headers_are_allowlisted_and_credentials_never_returned(self):
        headers = {
            "Authorization": "Bearer TOPSECRET",
            "X-Webhook-Signature": "v1=signature",
            "X-Api-Key": "TOPSECRET",
            "Content-Type": "application/json",
            "X-Invisible-Credential": "TOPSECRET",
        }
        result = safe_headers(headers)
        self.assertEqual(result["Authorization"], REDACTED)
        self.assertEqual(result["Content-Type"], "application/json")
        self.assertNotIn("X-Invisible-Credential", result)
        self.assertNotIn("TOPSECRET", json.dumps(result))

    def test_url_discards_userinfo_query_and_unguessable_path_values(self):
        result = safe_url(
            "https://user:secret@example.com/hook/"
            "abcdefghijabcdefghijabcdefghij?api_key=TOPSECRET#fragment"
        )
        self.assertTrue(result.startswith("https://example.com/hook/"))
        for secret in ("user", "secret", "TOPSECRET", "abcdefghijabcdefghijabcdefghij"):
            self.assertNotIn(secret, result)
        self.assertIn(REDACTED, result)

    def test_plaintext_legacy_response_cannot_leak_unknown_secrets(self):
        self.assertEqual(safe_body("ok"), "ok")
        self.assertEqual(safe_body("unknown-key-and-value=TOPSECRET"), OMITTED)
        self.assertEqual(
            safe_body('{"ok":true,"refresh_token":"TOPSECRET"}'),
            '{"ok":true,"refresh_token":"[REDACTED]"}',
        )
        self.assertEqual(safe_text("Bearer TOPSECRET"), REDACTED)

    def test_acronym_credentials_are_redacted_before_storage(self):
        value = safe_body(
            '{"API_KEY":"opaque-secret","APIKey":"second-secret",'
            '"ACCESS_TOKEN":"third-secret","status":"ok"}'
        )
        for secret in ("opaque-secret", "second-secret", "third-secret"):
            self.assertNotIn(secret, value)
        self.assertEqual(json.loads(value)["API_KEY"], REDACTED)

    def test_short_capability_paths_and_expanded_paths_are_safe_and_bounded(self):
        path = "https://receiver.example/hooks/0123456789abcdefabcd"
        self.assertNotIn("0123456789abcdefabcd", safe_url(path))
        url = "https://receiver.example/" + "/".join(["secret", "x"] * 80)
        result = safe_url(url)
        self.assertLessEqual(len(result), 600)
        self.assertNotIn("/secret/x", result)

    def test_bounded_text_includes_marker_inside_column_width(self):
        value = safe_text("Z" * 1000, limit=240)
        self.assertEqual(len(value), 240)
        self.assertTrue(value.endswith("[TRUNCATED]"))


class EndpointAdminSecretTests(TestCase):
    def test_public_urlconf_does_not_serve_admin_with_debug_off(self):
        for url in ("/admin", "/admin/", "/admin/login/"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url, secure=True).status_code, 404)

    @override_settings(ROOT_URLCONF=__name__)
    def test_admin_get_does_not_reveal_destination_signing_secret(self):
        admin = get_user_model().objects.create_superuser(
            username="admin-secret-test", email="admin@example.com", password="test-only"
        )
        account = Account.objects.create(name="Admin secrets", slug="admin-secrets")
        project = Project.objects.create(account=account, name="Test", slug="test")
        endpoint = Endpoint.objects.create(
            project=project, name="Test", url="https://example.com/hooks"
        )
        self.client.force_login(admin)
        response = self.client.get(f"/admin/webhooks/endpoint/{endpoint.pk}/change/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, endpoint.signing_secret)
        self.assertNotContains(response, 'name="signing_secret"')


class SecureActivityAPITests(TestCase):
    def setUp(self):
        user = get_user_model()
        self.owner = user.objects.create_user(username="dev@x.com", email="dev@x.com")
        self.viewer = user.objects.create_user(
            username="viewer@x.com", email="viewer@x.com"
        )
        account = Account.objects.create(name="Main", slug="activity-main")
        separate = Account.objects.create(name="Separate", slug="activity-separate")
        self.project = Project.objects.create(account=account, name="Dev", slug="dev")
        self.staging = Project.objects.create(
            account=account, name="Staging", slug="staging"
        )
        self.foreign = Project.objects.create(
            account=separate, name="Foreign", slug="foreign"
        )
        AccountMembership.objects.create(
            account=account, user=self.owner, role=AccountMembership.Role.DEVELOPER
        )
        AccountMembership.objects.create(
            account=account, user=self.viewer, role=AccountMembership.Role.VIEWER
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project,
            name="Payments",
            url="https://example.com/hook?token=TOPSECRET",
        )
        self.foreign_endpoint = Endpoint.objects.create(
            project=self.foreign, name="Foreign", url="https://example.com/private"
        )
        self.event = Event.objects.create(
            endpoint=self.endpoint,
            event_type="payment.completed",
            payload={"order_id": "p123", "access_token": "TOPSECRET"},
            api_key_name="Production key",
            api_key_prefix="a1b2c3d4",
            client_user_agent="test-client/1.0",
            status=Event.Status.FAILED,
        )
        DeliveryAttempt.objects.create(
            event=self.event,
            attempt_number=1,
            status_code=503,
            response_body='{"token":"TOPSECRET","status":"error"}',
            request_body='{"password":"TOPSECRET","ok":true}',
            request_url="https://example.com/hook?token=TOPSECRET",
            request_headers={
                "Authorization": "Bearer TOPSECRET",
                "Content-Type": "application/json",
            },
            response_headers={
                "Set-Cookie": "TOPSECRET",
                "Content-Type": "application/json",
            },
            error="Remote server error",
        )
        Event.objects.create(
            endpoint=self.foreign_endpoint,
            event_type="private.event",
            payload={},
        )
        self.client = APIClient()
        self.authorize(self.owner)

    def authorize(self, user):
        _, token = ControlToken.issue(
            user=user, name="Session", expires_at=timezone.now() + timedelta(hours=1)
        )
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + token)

    def path(self, suffix=""):
        return "/control/v1/projects/" + str(self.project.pk) + "/events/" + suffix

    def test_detail_redacts_legacy_records_and_preserves_diagnostics(self):
        response = self.client.get(self.path(str(self.event.pk) + "/"))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["payload"]["access_token"], REDACTED)
        self.assertEqual(response.data["payload"]["order_id"], "p123")
        attempt = response.data["attempts"][0]
        self.assertEqual(attempt["status_code"], 503)
        self.assertEqual(attempt["request_headers"]["Authorization"], REDACTED)
        self.assertEqual(attempt["response_headers"]["Set-Cookie"], REDACTED)
        self.assertEqual(json.loads(attempt["response_body"])["token"], REDACTED)
        self.assertEqual(json.loads(attempt["request_body"])["password"], REDACTED)
        self.assertNotIn("TOPSECRET", str(response.data))
        self.assertEqual(response.data["api_key_identifier"], "whrk_a1b2c3d4_…")

    def test_inspector_page_sizes(self):
        Event.objects.bulk_create([
            Event(endpoint=self.endpoint, event_type="invoice.paid", payload={})
            for _ in range(105)
        ])
        for requested, expected in [(5, 5), (10, 10), (20, 20), (50, 50), (100, 100), (101, 100)]:
            with self.subTest(page_size=requested):
                params = {"page_size": requested, "event_type": "invoice.paid"}
                first = self.client.get(self.path(), params).json()
                second = self.client.get(self.path(), {**params, "page": 2}).json()
                self.assertEqual(first["count"], 105)
                self.assertEqual(len(first["results"]), expected)
                self.assertEqual(len(second["results"]), min(expected, 105 - expected))
                first_ids = {row["id"] for row in first["results"]}
                self.assertTrue(first_ids.isdisjoint(row["id"] for row in second["results"]))
                self.assertIn(f"page_size={requested}", first["next"])
        self.assertEqual(len(self.client.get(self.path()).json()["results"]), 25)

    def test_filters_are_scoped_and_validate_inputs(self):
        self.assertEqual(
            self.client.get(self.path(), {"http_status": "503"}).data["count"], 1
        )
        self.assertEqual(
            self.client.get(self.path(), {"http_status": "200"}).data["count"], 0
        )
        self.assertEqual(
            self.client.get(self.path(), {"origin": "api"}).data["count"], 1
        )
        self.assertEqual(
            self.client.get(self.path(), {"origin": "incoming"}).data["count"], 0
        )
        self.assertEqual(
            self.client.get(self.path(), {"q": str(self.event.pk)}).data["count"], 1
        )
        self.assertEqual(
            self.client.get(self.path(), {"q": "payment"}).data["count"], 1
        )
        self.assertEqual(
            self.client.get(self.path(), {"endpoint": str(self.endpoint.pk)}).data[
                "count"
            ],
            1,
        )
        self.assertEqual(
            self.client.get(self.path(), {"from_date": "2099-01-01"}).data["count"], 0
        )
        for query in (
            {"http_status": "bad"},
            {"origin": "unknown"},
            {"from_date": "bad"},
            {"source_id": "nope"},
        ):
            self.assertEqual(self.client.get(self.path(), query).status_code, 400)

    def test_export_respects_project_and_roles_and_never_exposes_secrets(self):
        for fmt in ("csv", "json"):
            response = self.client.get(self.path("export/"), {"export_type": fmt})
            self.assertEqual(
                response.status_code,
                200,
                getattr(response, "data", response.content[:500]),
            )
            self.assertIn("attachment;", response["Content-Disposition"])
            self.assertEqual(response["Cache-Control"], "private, no-store")
            self.assertNotIn(b"TOPSECRET", response.content)
            self.assertNotIn(b"private.event", response.content)
        self.authorize(self.viewer)
        self.assertEqual(self.client.get(self.path("export/")).status_code, 403)
        # Viewer can still inspect only their workspace's redacted logs.
        self.assertEqual(self.client.get(self.path()).status_code, 200)
        self.assertEqual(
            self.client.get(
                "/control/v1/projects/" + str(self.foreign.pk) + "/events/"
            ).status_code,
            404,
        )

    def test_export_empty_result_is_not_a_download_for_csv_or_json(self):
        for fmt in ("csv", "json"):
            for filters in (
                {"status": Event.Status.DELIVERED},
                {"from_date": "2099-01-01"},
            ):
                response = self.client.get(
                    self.path("export/"),
                    {**filters, "export_type": fmt},
                )
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.data["code"], "NO_EVENTS_TO_EXPORT")
                self.assertNotIn("Content-Disposition", response)
                self.assertEqual(response["Cache-Control"], "private, no-store")

            empty_project_url = (
                "/control/v1/projects/" + str(self.staging.pk) + "/events/export/"
            )
            response = self.client.get(
                empty_project_url, {"export_type": fmt}
            )
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.data["code"], "NO_EVENTS_TO_EXPORT")
            self.assertNotIn("Content-Disposition", response)

    def test_csv_export_prevents_spreadsheet_formula_injection(self):
        Event.objects.create(
            endpoint=self.endpoint, event_type="=HYPERLINK('https://bad')", payload={}
        )
        response = self.client.get(self.path("export/"), {"export_type": "csv"})
        self.assertEqual(
            response.status_code, 200, getattr(response, "data", response.content[:500])
        )
        self.assertIn(b"'=HYPERLINK", response.content)

    @patch("apps.webhooks.views.deliver_event.delay")
    def test_api_key_attribution_is_masked_and_stored_without_credential(self, delay):
        key, raw = APIKey.issue(project=self.project, name="Integration")
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                "/api/v1/events/",
                {
                    "endpoint": str(self.endpoint.pk),
                    "event_type": "test.sent",
                    "payload": {"foo": "bar"},
                },
                format="json",
                HTTP_USER_AGENT="worker/2.0",
            )
        self.assertEqual(response.status_code, 201, response.data)
        event = Event.objects.get(id=response.data["id"])
        self.assertEqual(event.api_key_name, "Integration")
        self.assertEqual(event.api_key_prefix, key.prefix)
        self.assertEqual(event.client_user_agent, "worker/2.0")
        self.assertNotIn(raw, str(event.__dict__))
        delay.assert_called_once()


class SecureDeliveryPersistenceTests(TestCase):
    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.stream_delivery")
    def test_worker_persists_redacted_wire_diagnostics(self, stream, validate):
        account = Account.objects.create(name="Worker", slug="activity-worker")
        project = Project.objects.create(account=account, name="Test", slug="test")
        endpoint = Endpoint.objects.create(
            project=project,
            name="Receiver",
            url="https://example.com/webhook?authorization=TOPSECRET",
        )
        event = Event.objects.create(
            endpoint=endpoint,
            event_type="payment.succeeded",
            payload={"payment_id": "123", "password": "TOPSECRET"},
        )
        response = Mock(
            status_code=200,
            headers={"Content-Type": "application/json", "Set-Cookie": "TOPSECRET"},
        )
        response.iter_bytes.return_value = [b'{"ok":true,"token":"TOPSECRET"}']
        stream.return_value.__enter__.return_value = response
        deliver_event.run(str(event.pk))
        attempt = DeliveryAttempt.objects.get(event=event)
        self.assertEqual(attempt.request_method, "POST")
        self.assertEqual(attempt.response_headers["Set-Cookie"], REDACTED)
        self.assertEqual(attempt.request_headers["X-Webhook-Signature"], REDACTED)
        self.assertEqual(json.loads(attempt.request_body)["data"]["password"], REDACTED)
        self.assertEqual(json.loads(attempt.response_body)["token"], REDACTED)
        self.assertNotIn(
            "TOPSECRET",
            str(
                {
                    "url": attempt.request_url,
                    "request_headers": attempt.request_headers,
                    "response_headers": attempt.response_headers,
                    "request_body": attempt.request_body,
                    "response_body": attempt.response_body,
                    "error": attempt.error,
                }
            ),
        )
