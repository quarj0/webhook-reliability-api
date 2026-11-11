"""Reject values that cannot be stored in PostgreSQL JSONB or sent as UTF-8."""

import hashlib
import hmac
import json
import time

from django.test import override_settings
from rest_framework.test import APITestCase

from apps.ingress.models import IncomingMessage, IncomingReceipt, IncomingSource
from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project, UsageMonthly


class PayloadValidationTests(APITestCase):
    def setUp(self):
        account = Account.objects.create(name="Payload checks", slug="payload-checks")
        self.project = Project.objects.create(account=account, name="Test", slug="test")
        _, key = APIKey.issue(project=self.project, name="Test")
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {key}"}
        self.targets = [
            Endpoint.objects.create(
                project=self.project, name=f"Receiver {i}", url="https://example.com/hooks"
            )
            for i in range(2)
        ]

    def test_invalid_payloads_are_rejected_by_all_outbound_submission_shapes(self):
        for payload in (
            {"value": "\ud800"},
            {"\udfff": "value"},
            {"nested": [{"value": "\x00"}]},
            {"\x00": "value"},
            {"value": "OVERFLOW"},
        ):
            deliveries = [
                {"endpoint": str(target.pk), "event_type": "test", "payload": payload}
                for target in self.targets
            ]
            for path, body in (
                ("/api/v1/events/", deliveries[0]),
                ("/api/v1/events/fanout/", {
                    "endpoints": [str(target.pk) for target in self.targets],
                    "event_type": "test", "payload": payload,
                }),
                ("/api/v1/events/fanout/", {"deliveries": deliveries}),
            ):
                with self.subTest(payload=ascii(payload), path=path, fields=list(body)):
                    raw = json.dumps(body).replace('"OVERFLOW"', "1e9999").encode()
                    response = self.client.post(
                        path, raw, content_type="application/json",
                        HTTP_IDEMPOTENCY_KEY="payload-validation", **self.auth,
                    )
                    self.assertEqual(response.status_code, 400)
                    self.assertFalse(Event.objects.exists())
                    self.assertFalse(UsageMonthly.objects.exists())

    def test_valid_unicode_and_literal_escape_sequences_are_preserved(self):
        payload = {"label": "Accra 🇬🇭", "literal": r"\u0000", "nested": [None, 12]}
        response = self.client.post(
            "/api/v1/events/",
            {"endpoint": str(self.targets[0].pk), "event_type": "test", "payload": payload},
            format="json", **self.auth,
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Event.objects.get().payload, payload)

    def test_event_types_must_be_safe_http_header_values(self):
        for event_type in ("charge.é", "charge\r\nX-Injected: yes", "charge\ttest"):
            row = {
                "endpoint": str(self.targets[0].pk), "event_type": event_type,
                "payload": {"ok": True},
            }
            other = {**row, "endpoint": str(self.targets[1].pk)}
            for path, body in (
                ("/api/v1/events/", row),
                ("/api/v1/events/fanout/", {
                    "endpoints": [str(target.pk) for target in self.targets],
                    "event_type": event_type, "payload": {"ok": True},
                }),
                ("/api/v1/events/fanout/", {"deliveries": [row, other]}),
            ):
                with self.subTest(event_type=event_type, path=path):
                    result = self.client.post(
                        path, body, format="json",
                        HTTP_IDEMPOTENCY_KEY="invalid-event-type", **self.auth,
                    )
                    self.assertEqual(result.status_code, 400)
                    self.assertFalse(Event.objects.exists())
                    self.assertFalse(UsageMonthly.objects.exists())

    @override_settings(
        WEBHOOK_INGRESS_ENABLED=True,
        WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
    )
    def test_validly_signed_but_unstorable_inbound_json_creates_no_receipt_or_charge(self):
        source = IncomingSource.objects.create(
            project=self.project, name="Test", provider="custom", routing="rules",
            signing_secret="payload-validation-secret",
        )
        for value in (b'"\\ud800"', b'"\\u0000"', b"1e9999"):
            with self.subTest(value=value):
                raw = b'{"id":"bad-payload","type":"test","data":{"value":' + value + b"}}"
                timestamp = str(int(time.time()))
                signature = hmac.new(
                    source.get_signing_secret().encode(),
                    timestamp.encode() + b"." + raw, hashlib.sha256,
                ).hexdigest()
                response = self.client.post(
                    f"/ingest/v1/{source.pk}/", raw, content_type="application/json",
                    HTTP_X_WEBHOOK_TIMESTAMP=timestamp,
                    HTTP_X_WEBHOOK_SIGNATURE=f"sha256={signature}",
                )
                self.assertEqual(response.status_code, 400)
                self.assertFalse(IncomingReceipt.objects.exists())
                self.assertFalse(IncomingMessage.objects.exists())
                self.assertFalse(Event.objects.exists())
                self.assertFalse(UsageMonthly.objects.exists())
