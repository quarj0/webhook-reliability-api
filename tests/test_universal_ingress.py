import hashlib
import hmac
import json
import time
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.ingress.models import (
    EventRoute,
    IncomingDelivery,
    IncomingMessage,
    IncomingReceipt,
    IncomingRouteReceipt,
    IncomingSource,
    ReferenceBinding,
    ReferenceRegistrationKey,
)
from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project, UsageMonthly
from tests.project_fixtures import grant_test_team


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
)
class UniversalIngressAPITests(APITestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Alpha", slug="alpha-ingress")
        self.project = Project.objects.create(
            account=self.account, name="Alpha", slug="alpha", monthly_event_quota=100
        )
        _, self.raw_key = APIKey.issue(project=self.project, name="Alpha key")
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.raw_key}"}
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="VoteEasy", url="https://example.com/voteeasy"
        )
        self.second_endpoint = Endpoint.objects.create(
            project=self.project, name="Lodvex", url="https://example.com/lodvex"
        )
        self.outside = Project.objects.create(
            account=Account.objects.create(name="Other", slug="other-ingress"),
            name="Outside",
            slug="outside",
        )
        _, self.other_key = APIKey.issue(project=self.outside, name="Outside key")
        self.other_auth = {"HTTP_AUTHORIZATION": f"Bearer {self.other_key}"}
        self.other_endpoint = Endpoint.objects.create(
            project=self.outside, name="External", url="https://example.org/webhook"
        )

    def make_source(
        self, provider="custom", routing="rules", secret="test-source-secret"
    ):
        return IncomingSource.objects.create(
            project=self.project,
            name=provider,
            provider=provider,
            routing=routing,
            signing_secret=secret,
        )

    def sign(self, source, raw, **extra):
        if source.provider == "paystack":
            key = "HTTP_X_PAYSTACK_SIGNATURE"
            val = hmac.new(
                source.get_signing_secret().encode(), raw, hashlib.sha512
            ).hexdigest()
        elif source.provider == "github":
            key = "HTTP_X_HUB_SIGNATURE_256"
            val = (
                "sha256="
                + hmac.new(
                    source.get_signing_secret().encode(), raw, hashlib.sha256
                ).hexdigest()
            )
        elif source.provider == "stripe":
            key = "HTTP_STRIPE_SIGNATURE"
            timestamp = int(time.time())
            val = (
                f"t={timestamp},v1="
                + hmac.new(
                    source.get_signing_secret().encode(),
                    f"{timestamp}.".encode() + raw,
                    hashlib.sha256,
                ).hexdigest()
            )
        else:
            key = "HTTP_X_WEBHOOK_SIGNATURE"
            timestamp = str(int(time.time()))
            val = (
                "sha256="
                + hmac.new(
                    source.get_signing_secret().encode(),
                    timestamp.encode() + b"." + raw,
                    hashlib.sha256,
                ).hexdigest()
            )
            extra["HTTP_X_WEBHOOK_TIMESTAMP"] = timestamp
        return {key: val, **extra}

    def ingest(self, source, payload, **headers):
        raw = json.dumps(payload, separators=(",", ":")).encode()
        return self.client.post(
            f"/ingest/v1/{source.id}/",
            raw,
            content_type="application/json",
            **self.sign(source, raw, **headers),
        )

    def test_project_key_can_register_source_but_never_reveal_secrets_on_read(self):
        created = self.client.post(
            "/api/v1/sources/",
            {"name": "Custom", "provider": "custom", "routing": "rules"},
            format="json",
            **self.auth,
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertTrue(created.data["signing_secret"])
        self.assertIn("/ingest/v1/", created.data["ingest_url"])
        source_id = created.data["id"]

        read = self.client.get(f"/api/v1/sources/{source_id}/", **self.auth)
        self.assertEqual(read.status_code, 200)
        self.assertNotIn("signing_secret", read.data)
        listed = self.client.get("/api/v1/sources/", **self.auth)
        self.assertNotIn("signing_secret", listed.data["results"][0])
        self.assertEqual(
            self.client.get(
                f"/api/v1/sources/{source_id}/", **self.other_auth
            ).status_code,
            404,
        )
        self.assertEqual(self.client.get("/api/v1/sources/").status_code, 401)

    def test_provider_source_requires_secret_and_never_echoes_it(self):
        missing = self.client.post(
            "/api/v1/sources/",
            {"name": "Paystack", "provider": "paystack"},
            format="json",
            **self.auth,
        )
        self.assertEqual(missing.status_code, 400)
        added = self.client.post(
            "/api/v1/sources/",
            {
                "name": "Paystack",
                "provider": "paystack",
                "signing_secret": "private-merchant-key",
                "routing": "reference",
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(added.status_code, 201)
        self.assertNotIn("signing_secret", added.data)

    def test_stripe_source_without_secret_starts_disabled_even_if_requested_active(
        self,
    ):
        response = self.client.post(
            "/api/v1/sources/",
            {"name": "Stripe webhook", "provider": "stripe", "is_active": True},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 201)
        self.assertFalse(response.data["is_active"])
        self.assertNotIn("signing_secret", response.data)
        source = IncomingSource.objects.get(id=response.data["id"])
        self.assertFalse(source.is_active)
        self.assertTrue(source.signing_secret.startswith("enc:v1:"))
        self.assertEqual(
            self.ingest(source, {"type": "checkout.session.completed"}).status_code, 404
        )

        configured = self.client.post(
            f"/api/v1/sources/{source.id}/rotate-secret/",
            {"signing_secret": "whsec_example"},
            format="json",
            **self.auth,
        )
        self.assertEqual(configured.status_code, 200)
        enabled = self.client.patch(
            f"/api/v1/sources/{source.id}/",
            {"is_active": True},
            format="json",
            **self.auth,
        )
        self.assertEqual(enabled.status_code, 200)
        source.refresh_from_db()
        self.assertTrue(source.is_active)
        self.assertEqual(source.get_signing_secret(), "whsec_example")

    def test_stripe_source_rejects_payment_api_key_as_webhook_secret(self):
        wrong = self.client.post(
            "/api/v1/sources/",
            {
                "name": "Stripe",
                "provider": "stripe",
                "signing_secret": "sk_test_example",
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(wrong.status_code, 400)
        self.assertIn("signing_secret", wrong.data)

    def test_cross_tenant_routes_and_bindings_rejected(self):
        source = self.make_source()
        route = self.client.post(
            "/api/v1/routes/",
            {"source": str(source.id), "endpoint": str(self.other_endpoint.id)},
            format="json",
            **self.auth,
        )
        self.assertEqual(route.status_code, 400)
        self.assertEqual(EventRoute.objects.count(), 0)
        src_ref = self.make_source(routing="reference")
        binding = self.client.post(
            "/api/v1/reference-bindings/",
            {
                "source": str(src_ref.id),
                "endpoint": str(self.other_endpoint.id),
                "reference": "order-1",
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(binding.status_code, 400)
        self.assertEqual(ReferenceBinding.objects.count(), 0)

    @patch("apps.ingress.views.deliver_event.delay")
    def test_signed_fanout_deduplicates_and_bills_one_ingress(self, delay):
        self.project.monthly_event_quota = 1
        self.project.save(update_fields=["monthly_event_quota"])
        source = self.make_source()
        for endpoint in (self.endpoint, self.second_endpoint):
            EventRoute.objects.create(
                source=source, endpoint=endpoint, event_pattern="booking.*"
            )
        payload = {"id": "evt-1", "type": "booking.confirmed", "data": {"room": "B-5"}}

        with self.captureOnCommitCallbacks(execute=True):
            first = self.ingest(source, payload)
        again = self.ingest(source, payload)

        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(again.status_code, 200)
        self.assertFalse(first.data["duplicate"])
        self.assertTrue(again.data["duplicate"])
        self.assertEqual(first.data["id"], again.data["id"])
        self.assertEqual(first.data["routed"], 2)
        self.assertEqual(Event.objects.count(), 2)
        self.assertEqual(IncomingMessage.objects.count(), 1)
        self.assertEqual(IncomingDelivery.objects.count(), 2)
        self.assertEqual(
            UsageMonthly.objects.get(project=self.project).events_ingested, 1
        )
        self.assertEqual(delay.call_count, 2)
        self.assertEqual(
            len(set(Event.objects.values_list("idempotency_key", flat=True))), 1
        )

    @patch("apps.ingress.views.deliver_event.delay")
    def test_source_default_signed_delivery_bills_distinct_sources_once(self, delay):
        self.project.monthly_event_quota = 2
        self.project.save(update_fields=["monthly_event_quota"])
        sources = [self.make_source(secret=f"test-source-{i}") for i in range(105)]
        EventRoute.objects.bulk_create([
            EventRoute(source=source, endpoint=self.endpoint, event_pattern="*",
                       is_source_default=True)
            for source in sources
        ])
        payload = {"id": "shared-provider-local-id", "type": "booking.confirmed"}
        with self.captureOnCommitCallbacks(execute=True):
            first = self.ingest(sources[0], payload)
            second = self.ingest(sources[-1], payload)
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(second.status_code, 200, second.data)
        self.assertNotEqual(first.data["id"], second.data["id"])
        duplicate = self.ingest(sources[-1], payload)
        self.assertTrue(duplicate.data["duplicate"])
        self.assertEqual(duplicate.data["id"], second.data["id"])
        self.assertEqual(UsageMonthly.objects.get(project=self.project).events_ingested, 2)
        self.assertEqual(IncomingMessage.objects.count(), 2)
        self.assertEqual(Event.objects.count(), 2)
        self.assertEqual(delay.call_count, 2)

    @override_settings(HOOKSTRIDE_FREE_ACTIVE_ROUTE_LIMIT=0)
    def test_legacy_default_route_conversion_requires_custom_capacity(self):
        source = self.make_source()
        route = EventRoute.objects.create(
            source=source, endpoint=self.endpoint, event_pattern="*", is_source_default=True,
        )
        path = f"/api/v1/routes/{route.pk}/"
        denied = self.client.patch(path, {"event_pattern": "booking.created"},
                                   format="json", **self.auth)
        self.assertEqual(denied.status_code, 403, denied.data)
        route.refresh_from_db()
        self.assertTrue(route.is_source_default)
        self.assertEqual(route.event_pattern, "*")
        paused = self.client.patch(path, {"is_active": False}, format="json", **self.auth)
        self.assertEqual(paused.status_code, 200, paused.data)
        resumed = self.client.patch(path, {"is_active": True}, format="json", **self.auth)
        self.assertEqual(resumed.status_code, 200, resumed.data)

    def test_signature_required_and_payload_tampering_rejected(self):
        source = self.make_source()
        raw = b'{"id":"evt-1","type":"secure.action"}'
        no_signature = self.client.post(
            f"/ingest/v1/{source.id}/", raw, content_type="application/json"
        )
        self.assertEqual(no_signature.status_code, 401)
        auth_headers = self.sign(source, raw)
        tampered = self.client.post(
            f"/ingest/v1/{source.id}/",
            b'{"id":"evt-1","type":"secure.evil"}',
            content_type="application/json",
            **auth_headers,
        )
        self.assertEqual(tampered.status_code, 401)
        self.assertEqual(IncomingMessage.objects.count(), 0)

    def test_signed_invalid_payload_does_not_disclose_parser_exception(self):
        from apps.ingress.verification import InvalidPayload

        source = self.make_source()
        with patch("apps.ingress.views.parse_message",
                   side_effect=InvalidPayload("INTERNAL fixture secret")):
            response = self.ingest(source, {"type": "order.created"})
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("payload", response.data)
        self.assertNotIn("INTERNAL", str(response.data))
        self.assertFalse(Event.objects.exists())

    def test_reusing_custom_id_with_different_payload_conflicts(self):
        source = self.make_source()
        a = self.ingest(source, {"id": "repeat", "type": "event.a"})
        b = self.ingest(source, {"id": "repeat", "type": "event.b"})
        self.assertEqual(a.status_code, 200)
        self.assertEqual(b.status_code, 409)
        self.assertEqual(IncomingMessage.objects.count(), 1)

    def test_quota_failure_rolls_back_entire_message(self):
        self.project.monthly_event_quota = 0
        self.project.save(update_fields=["monthly_event_quota"])
        source = self.make_source()
        reply = self.ingest(source, {"id": "evt-1", "type": "something"})
        self.assertEqual(reply.status_code, 429)
        self.assertEqual(IncomingMessage.objects.count(), 0)

    def test_inactive_sources_cannot_ingest(self):
        source = self.make_source()
        source.is_active = False
        source.save(update_fields=["is_active"])
        self.assertEqual(self.ingest(source, {"type": "event"}).status_code, 404)

    @override_settings(
        HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False,
        WEBHOOK_ADVANCED_ROUTE_CONDITIONS_ENABLED=False,
        WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED=False,
        GO_DELIVERY_PROJECT_ID="",
        GO_DASHBOARD_PROJECT_ID="",
    )
    def test_paid_legacy_typed_route_needs_no_pilot_or_operator_flag(self):
        from django.core.exceptions import ValidationError

        source = self.make_source()
        rule = {
            "mode": "all",
            "rules": [{"path": "data.paid", "op": "eq", "value": True}],
        }
        with self.assertRaises(ValidationError):
            EventRoute.objects.create(
                source=source, endpoint=self.endpoint, event_pattern="",
                condition_pattern="order.*", conditions=rule,
            )

        grant_test_team(self.account, self.project)
        source.refresh_from_db()
        EventRoute.objects.create(
            source=source, endpoint=self.endpoint, event_pattern="",
            condition_pattern="order.*", conditions=rule,
        )
        EventRoute.objects.create(
            source=source, endpoint=self.second_endpoint, event_pattern="inventory.*",
        )
        matched = self.ingest(source, {
            "id": "paid-match", "type": "order.updated", "data": {"paid": True},
        })
        wrong_type = self.ingest(source, {
            "id": "paid-wrong-type", "type": "order.updated", "data": {"paid": 1},
        })
        basic = self.ingest(source, {"id": "basic", "type": "inventory.updated"})
        self.assertEqual(matched.data["routed"], 1)
        self.assertEqual(wrong_type.data["routed"], 0)
        self.assertEqual(basic.data["routed"], 1)
        self.assertCountEqual(
            Event.objects.values_list("endpoint_id", flat=True),
            [self.endpoint.pk, self.second_endpoint.pk],
        )

    def test_json_field_filter_and_wildcard_only_route_expected_receiver(self):
        source = self.make_source()
        EventRoute.objects.create(
            source=source,
            endpoint=self.endpoint,
            event_pattern="verification.*",
            match_path="data.result",
            match_value="approved",
        )
        EventRoute.objects.create(
            source=source,
            endpoint=self.second_endpoint,
            event_pattern="booking.*",
        )
        accepted = self.ingest(
            source,
            {
                "id": "approve-1",
                "type": "verification.completed",
                "data": {"result": "approved"},
            },
        )
        ignored = self.ingest(
            source,
            {
                "id": "decline-1",
                "type": "verification.completed",
                "data": {"result": "declined"},
            },
        )
        self.assertEqual(accepted.data["routed"], 1)
        self.assertEqual(ignored.data["routed"], 0)
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(Event.objects.first().endpoint_id, self.endpoint.id)

    def test_paystack_reference_binding_ignores_untrusted_app_metadata(self):
        source = self.make_source(provider="paystack", routing="reference")
        ReferenceBinding.objects.create(
            source=source, endpoint=self.endpoint, reference="VE-101"
        )
        paystack_payload = {
            "event": "charge.success",
            "data": {
                "reference": "VE-101",
                "metadata": {"app_id": "lodvex"},
            },
        }
        received = self.ingest(source, paystack_payload)
        unknown = self.ingest(
            source,
            {
                "event": "charge.success",
                "data": {
                    "reference": "UNKNOWN",
                    "metadata": {"app_id": "voteeasy"},
                },
            },
        )
        self.assertEqual(received.status_code, 200, received.data)
        self.assertEqual(received.data["routed"], 1)
        self.assertEqual(unknown.data["routed"], 0)
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(Event.objects.first().endpoint_id, self.endpoint.id)

    def test_custom_reference_field_routes_without_provider_specific_code(self):
        source = self.make_source(provider="custom", routing="reference")
        source.reference_path = "context.transaction_id"
        source.save(update_fields=["reference_path"])
        ReferenceBinding.objects.create(
            source=source, endpoint=self.second_endpoint, reference="BOOK-2001"
        )
        delivered = self.ingest(
            source,
            {
                "type": "booking.paid",
                "context": {"transaction_id": "BOOK-2001"},
            },
        )
        self.assertEqual(delivered.status_code, 200, delivered.data)
        self.assertEqual(delivered.data["routed"], 1)
        self.assertEqual(Event.objects.get().endpoint_id, self.second_endpoint.id)
        unknown = self.ingest(
            source,
            {
                "type": "booking.paid",
                "context": {"transaction_id": "UNKNOWN"},
                "data": {"reference": "BOOK-2001"},
            },
        )
        self.assertEqual(unknown.data["routed"], 0)

    def test_bad_reference_field_selector_rejected(self):
        created = self.client.post(
            "/api/v1/sources/",
            {
                "name": "Custom",
                "provider": "custom",
                "routing": "reference",
                "reference_path": "__class__.unsafe[0]",
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(created.status_code, 400)
        self.assertEqual(IncomingSource.objects.count(), 0)

    def test_destination_scoped_reference_key_never_grants_project_access(self):
        grant_test_team(self.account, self.project)
        source = self.make_source(routing="reference")
        created = self.client.post(
            "/api/v1/reference-registration-keys/",
            {
                "source": str(source.id),
                "endpoint": str(self.endpoint.id),
                "name": "Voting app",
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(created.status_code, 201, created.data)
        token = created.data["token"]
        self.assertTrue(token.startswith("whrr_"))
        self.assertNotIn(token, ReferenceRegistrationKey.objects.get().masked_key)
        listed = self.client.get("/api/v1/reference-registration-keys/", **self.auth)
        self.assertNotIn(token, str(listed.data))
        own_only = self.client.get(
            "/api/v1/reference-registration-keys/", **self.other_auth
        )
        self.assertEqual(own_only.data["results"], [])

        limited = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        registered = self.client.post(
            "/ingest/v1/register-reference/",
            {"reference": "PAYMENT-A-101"},
            format="json",
            **limited,
        )
        self.assertEqual(registered.status_code, 201, registered.data)
        self.assertEqual(
            ReferenceBinding.objects.get(reference="PAYMENT-A-101").endpoint_id,
            self.endpoint.id,
        )
        retry = self.client.post(
            "/ingest/v1/register-reference/",
            {"reference": "PAYMENT-A-101"},
            format="json",
            **limited,
        )
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.data["id"], registered.data["id"])

        rejected = self.client.post(
            "/api/v1/routes/",
            {"source": str(source.id), "endpoint": str(self.endpoint.id)},
            format="json",
            **limited,
        )
        self.assertEqual(rejected.status_code, 401)

        other_key = self.client.post(
            "/api/v1/reference-registration-keys/",
            {
                "source": str(source.id),
                "endpoint": str(self.second_endpoint.id),
                "name": "Marketplace app",
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(other_key.status_code, 201, other_key.data)
        conflict = self.client.post(
            "/ingest/v1/register-reference/",
            {"reference": "PAYMENT-A-101"},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {other_key.data['token']}",
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(ReferenceBinding.objects.count(), 1)

        revoked = self.client.post(
            f"/api/v1/reference-registration-keys/{created.data['id']}/revoke/",
            {},
            format="json",
            **self.auth,
        )
        self.assertEqual(revoked.status_code, 200)
        denied = self.client.post(
            "/ingest/v1/register-reference/",
            {"reference": "PAYMENT-A-102"},
            format="json",
            **limited,
        )
        self.assertEqual(denied.status_code, 401)
        self.assertFalse(
            ReferenceBinding.objects.filter(reference="PAYMENT-A-102").exists()
        )

    def test_v2_registration_is_narrow_idempotent_and_returns_no_secret(self):
        grant_test_team(self.account, self.project)
        source = self.make_source(routing="reference")
        expiry = timezone.now() + timedelta(days=5)
        key, raw = ReferenceRegistrationKey.issue(
            source=source, endpoint=self.endpoint, name="Application A", expires_at=expiry,
        )
        _, other = ReferenceRegistrationKey.issue(
            source=source, endpoint=self.second_endpoint, name="Application B", expires_at=expiry,
        )
        path = "/control/v2/incoming/register-reference/"

        def register(token, **values):
            return self.client.post(
                path, values, format="json", HTTP_AUTHORIZATION=f"Bearer {token}",
            )

        assert register(self.raw_key, reference="ORDER-A").status_code == 401
        injected = register(raw, reference="ORDER-A", endpoint=str(self.other_endpoint.pk))
        assert injected.status_code == 400
        assert register(raw, reference=12345).status_code == 400
        assert not ReferenceBinding.objects.exists()
        created = register(raw, reference="ORDER-A")
        assert created.status_code == 201
        assert created["Cache-Control"] == "private, no-store"
        assert raw not in created.content.decode()
        duplicate = register(raw, reference="ORDER-A")
        assert duplicate.status_code == 200
        assert duplicate.data == created.data
        assert register(other, reference="ORDER-A").status_code == 409
        assert ReferenceBinding.objects.get().endpoint_id == self.endpoint.pk
        ReferenceRegistrationKey.objects.filter(pk=key.pk).update(is_active=False)
        assert register(raw, reference="AFTER-REVOCATION").status_code == 401
        assert ReferenceBinding.objects.count() == 1

    def test_v2_registration_preserves_legacy_provider_bindings_and_ingestion(self):
        grant_test_team(self.account, self.project)
        providers = {
            "custom": {"type": "payment.confirmed", "data": {"reference": "KEEP"}},
            "paystack": {"event": "charge.success", "data": {"reference": "KEEP"}},
            "github": {"reference": "KEEP"},
            "stripe": {
                "type": "charge.succeeded", "id": "evt_keep",
                "data": {"object": {"metadata": {"reference": "KEEP"}}},
            },
        }
        for provider, payload in providers.items():
            with self.subTest(provider=provider):
                source = self.make_source(provider=provider, routing="reference")
                _, raw = ReferenceRegistrationKey.issue(
                    source=source, endpoint=self.endpoint, name=provider,
                    expires_at=timezone.now() + timedelta(days=5),
                )
                auth = {"HTTP_AUTHORIZATION": f"Bearer {raw}"}
                original = self.client.post(
                    "/ingest/v1/register-reference/", {"reference": "KEEP"}, format="json", **auth,
                )
                assert original.status_code == 201
                repeated = self.client.post(
                    "/control/v2/incoming/register-reference/", {"reference": "KEEP"},
                    format="json", **auth,
                )
                assert repeated.status_code == 200 and repeated.data == original.data
                received = self.ingest(source, payload)
                assert received.status_code == 200 and received.data["routed"] == 1
        bindings = ReferenceBinding.objects.filter(reference="KEEP", endpoint=self.endpoint)
        assert bindings.count() == 4

    def test_v2_registration_does_not_report_success_without_active_intake(self):
        grant_test_team(self.account, self.project)
        source = self.make_source(routing="reference")
        key, raw = ReferenceRegistrationKey.issue(
            source=source, endpoint=self.endpoint, name="Application",
            expires_at=timezone.now() + timedelta(days=5),
        )

        def register():
            return self.client.post(
                "/control/v2/incoming/register-reference/", {"reference": "NOT-WRITTEN"},
                format="json", HTTP_AUTHORIZATION=f"Bearer {raw}",
            )

        with override_settings(LEGACY_WEBHOOK_API_ENABLED=False):
            assert register().status_code == 503
        IncomingSource.objects.filter(pk=source.pk).update(go_managed=True)
        assert register().status_code == 503
        IncomingSource.objects.filter(pk=source.pk).update(go_managed=False, routing="rules")
        assert register().status_code == 401
        IncomingSource.objects.filter(pk=source.pk).update(routing="reference")
        ReferenceRegistrationKey.objects.filter(pk=key.pk).update(endpoint_id=self.other_endpoint.pk)
        assert register().status_code == 401
        assert not ReferenceBinding.objects.exists()

    def test_v2_go_registration_requires_a_committed_projection_receipt(self):
        grant_test_team(self.account, self.project)
        source = self.make_source(routing="reference")
        IncomingSource.objects.filter(pk=source.pk).update(go_managed=True)
        _, raw = ReferenceRegistrationKey.issue(
            source=source, endpoint=self.endpoint, name="Go application",
            expires_at=timezone.now() + timedelta(days=5),
        )

        def register():
            return self.client.post(
                "/control/v2/incoming/register-reference/", {"reference": "RETRIED"},
                format="json", HTTP_AUTHORIZATION=f"Bearer {raw}",
            )

        with (
            override_settings(LEGACY_WEBHOOK_API_ENABLED=False),
            patch(
                "apps.ingress.registration.reference_target",
                return_value=("test", self.project.pk),
            ),
            patch("apps.ingress.registration.publish_reference_binding", side_effect=[False, True])
            as publish,
        ):
            pending = register()
            binding = ReferenceBinding.objects.get()
            assert pending.status_code == 503
            assert str(binding.id) not in pending.content.decode()
            retried = register()
            assert retried.status_code == 200
            assert retried.data == {"id": str(binding.id), "reference": "RETRIED"}

        assert publish.call_count == 2
        for call in publish.call_args_list:
            assert call.kwargs == {
                "workspace": self.account.id, "project": self.project.id,
                "source": source.id, "destination": self.endpoint.id,
                "binding": binding.id, "reference": "RETRIED",
            }
        assert ReferenceBinding.objects.count() == 1

    def test_registration_keys_respect_tenant_and_expiry(self):
        source = self.make_source(routing="reference")
        other_denied = self.client.post(
            "/api/v1/reference-registration-keys/",
            {"source": str(source.id), "endpoint": str(self.endpoint.id), "name": "X"},
            format="json",
            **self.other_auth,
        )
        self.assertEqual(other_denied.status_code, 404)
        created = self.client.post(
            "/api/v1/reference-registration-keys/",
            {"source": str(source.id), "endpoint": str(self.endpoint.id), "name": "A"},
            format="json",
            **self.auth,
        )
        self.assertEqual(created.status_code, 201)
        registration = ReferenceRegistrationKey.objects.get()
        registration.expires_at = timezone.now() - timedelta(seconds=1)
        registration.save(update_fields=["expires_at"])
        response = self.client.post(
            "/ingest/v1/register-reference/",
            {"reference": "EXPIRED-1"},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {created.data['token']}",
        )
        self.assertEqual(response.status_code, 401)

    def test_recurring_subscription_notifications_reuse_registered_owner(self):
        source = self.make_source(provider="custom", routing="reference")
        source.reference_path = "data.subscription_code"
        source.save(update_fields=["reference_path"])
        ReferenceBinding.objects.create(
            source=source,
            endpoint=self.second_endpoint,
            reference="SUB-MARKETPLACE-77",
        )
        for index, kind in enumerate(
            ("subscription.renewed", "subscription.cancelled")
        ):
            response = self.ingest(
                source,
                {
                    "id": f"evt-sub-{index}",
                    "type": kind,
                    "data": {"subscription_code": "SUB-MARKETPLACE-77"},
                },
            )
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["routed"], 1)
        self.assertEqual(
            list(Event.objects.values_list("endpoint_id", flat=True)),
            [self.second_endpoint.id, self.second_endpoint.id],
        )

    def test_github_signature_header_verified(self):
        source = self.make_source(provider="github")
        EventRoute.objects.create(
            source=source, endpoint=self.endpoint, event_pattern="github.event"
        )
        reply = self.ingest(
            source,
            {"ref": "refs/heads/main"},
            HTTP_X_GITHUB_EVENT="push",
            HTTP_X_GITHUB_DELIVERY=str(uuid.uuid4()),
        )
        self.assertEqual(reply.status_code, 200, reply.data)
        self.assertEqual(reply.data["routed"], 1)

    @patch("apps.ingress.verification.time.time", return_value=1000000)
    def test_stripe_timestamp_too_old_is_rejected(self, current_time):
        source = self.make_source(provider="stripe")
        raw = b'{"id":"evt_1","type":"charge.succeeded"}'
        stamp = 1000000 - 3600
        signature = hmac.new(
            source.get_signing_secret().encode(),
            f"{stamp}.".encode() + raw,
            hashlib.sha256,
        ).hexdigest()
        reply = self.client.post(
            f"/ingest/v1/{source.id}/",
            raw,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=f"t={stamp},v1={signature}",
        )
        self.assertEqual(reply.status_code, 401)

    def test_malformed_routing_rules_rejected(self):
        source = self.make_source()
        for invalid in ["booking.[abc]", "payment.*.created"]:
            response = self.client.post(
                "/api/v1/routes/",
                {
                    "source": str(source.id),
                    "endpoint": str(self.endpoint.id),
                    "event_pattern": invalid,
                },
                format="json",
                **self.auth,
            )
            self.assertEqual(response.status_code, 400)
        self.assertEqual(EventRoute.objects.count(), 0)

    def test_reference_is_unique_per_source(self):
        source = self.make_source(routing="reference")
        values = {
            "source": str(source.id),
            "endpoint": str(self.endpoint.id),
            "reference": "ORDER-123",
        }
        first = self.client.post(
            "/api/v1/reference-bindings/", values, format="json", **self.auth
        )
        second = self.client.post(
            "/api/v1/reference-bindings/", values, format="json", **self.auth
        )
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.data["id"], first.data["id"])
        self.assertEqual(ReferenceBinding.objects.count(), 1)
        conflicting = self.client.post(
            "/api/v1/reference-bindings/",
            {**values, "endpoint": str(self.second_endpoint.id)},
            format="json",
            **self.auth,
        )
        self.assertEqual(conflicting.status_code, 409)
        self.assertEqual(ReferenceBinding.objects.count(), 1)

    def test_inbound_event_history_is_tenant_isolated(self):
        source = self.make_source()
        self.ingest(source, {"type": "test.event", "id": "evt-1"})
        first = IncomingMessage.objects.get()
        own = self.client.get(f"/api/v1/inbound-events/{first.id}/", **self.auth)
        outside = self.client.get(
            f"/api/v1/inbound-events/{first.id}/", **self.other_auth
        )
        self.assertEqual(own.status_code, 200)
        self.assertEqual(outside.status_code, 404)
        self.assertNotIn("payload", own.data)

    def test_redispatch_after_registering_reference_does_not_duplicate(self):
        source = self.make_source(provider="paystack", routing="reference")
        paystack_payload = {
            "event": "charge.success",
            "data": {"reference": "VE-NEW-99"},
        }
        before = self.ingest(source, paystack_payload)
        self.assertEqual(before.status_code, 200)
        self.assertEqual(before.data["routed"], 0)

        bound = self.client.post(
            "/api/v1/reference-bindings/",
            {
                "source": str(source.id),
                "endpoint": str(self.endpoint.id),
                "reference": "VE-NEW-99",
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(bound.status_code, 201, bound.data)
        url = f"/api/v1/inbound-events/{before.data['id']}/redispatch/"
        first = self.client.post(url, {}, format="json", **self.auth)
        repeat = self.client.post(url, {}, format="json", **self.auth)
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(first.data["routed"], 1)
        self.assertTrue(repeat.data["duplicate"])
        self.assertEqual(Event.objects.count(), 1)

    def test_go_pilot_blocks_incoming_writes_and_redispatch(self):
        source = self.make_source()
        existing = self.ingest(source, {"type": "pilot.event", "id": "before-go"})
        self.assertEqual(existing.status_code, 200)
        EventRoute.objects.create(source=source, endpoint=self.endpoint)
        redispatch_url = f"/api/v1/inbound-events/{existing.data['id']}/redispatch/"

        with override_settings(GO_DELIVERY_PROJECT_ID=str(source.project_id)):
            incoming = self.ingest(source, {"type": "pilot.event", "id": "after-go"})
            redispatch = self.client.post(redispatch_url, {}, format="json", **self.auth)

        for response in (incoming, redispatch):
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.data["code"], "GO_DELIVERY_REQUIRED")
        self.assertEqual(IncomingMessage.objects.count(), 1)
        self.assertFalse(Event.objects.exists())

    @override_settings(WEBHOOK_MAX_FANOUT=1)
    def test_fanout_limit_failure_does_not_charge_or_store_event(self):
        source = self.make_source()
        for endpoint in (self.endpoint, self.second_endpoint):
            EventRoute.objects.create(source=source, endpoint=endpoint)
        reply = self.ingest(source, {"type": "any.event", "id": "evt-limit"})
        self.assertEqual(reply.status_code, 422)
        self.assertEqual(IncomingMessage.objects.count(), 0)
        self.assertEqual(Event.objects.count(), 0)
        self.assertEqual(UsageMonthly.objects.count(), 0)

    def test_expired_inbound_payload_is_removed_after_delivery_retention(self):
        source = self.make_source()
        EventRoute.objects.create(source=source, endpoint=self.endpoint)
        response = self.ingest(source, {"type": "old.event", "id": "evt-old"})
        message = IncomingMessage.objects.get(pk=response.data["id"])
        event = IncomingDelivery.objects.get(message=message).event
        Event.objects.filter(pk=event.pk).update(
            status=Event.Status.DELIVERED,
            created_at=timezone.now() - timedelta(days=61),
        )
        IncomingMessage.objects.filter(pk=message.pk).update(
            created_at=timezone.now() - timedelta(days=61)
        )
        call_command("prune_webhook_data", days=30)
        call_command("prune_inbound_messages", days=30)
        self.assertFalse(Event.objects.filter(pk=event.pk).exists())
        self.assertFalse(IncomingMessage.objects.filter(pk=message.pk).exists())
        self.assertEqual(IncomingReceipt.objects.count(), 1)
        repeated = self.ingest(source, {"type": "old.event", "id": "evt-old"})
        self.assertEqual(repeated.status_code, 200)
        self.assertTrue(repeated.data["duplicate"])
        self.assertEqual(Event.objects.count(), 0)

    def test_signing_secret_is_encrypted_and_bound_to_source_id(self):
        source = self.make_source(secret="provider-secret-only-in-runtime")
        self.assertTrue(source.signing_secret.startswith("enc:v1:"))
        self.assertNotIn("provider-secret", source.signing_secret)
        self.assertEqual(source.get_signing_secret(), "provider-secret-only-in-runtime")
        other = self.make_source(secret="another-provider-secret")
        from apps.ingress.secrets import decrypt_secret

        with self.assertRaises(ValueError):
            decrypt_secret(source.signing_secret, other.id)

    def test_custom_timestamp_is_required_and_old_signature_expires(self):
        source = self.make_source()
        raw = b'{"type":"updated"}'
        signature = hmac.new(
            source.get_signing_secret().encode(), raw, hashlib.sha256
        ).hexdigest()
        absent = self.client.post(
            f"/ingest/v1/{source.id}/",
            raw,
            content_type="application/json",
            HTTP_X_WEBHOOK_SIGNATURE=f"sha256={signature}",
        )
        self.assertEqual(absent.status_code, 401)
        ts = str(int(time.time()) - 3600)
        sig = hmac.new(
            source.get_signing_secret().encode(),
            ts.encode() + b"." + raw,
            hashlib.sha256,
        ).hexdigest()
        stale = self.client.post(
            f"/ingest/v1/{source.id}/",
            raw,
            content_type="application/json",
            HTTP_X_WEBHOOK_TIMESTAMP=ts,
            HTTP_X_WEBHOOK_SIGNATURE=f"sha256={sig}",
        )
        self.assertEqual(stale.status_code, 401)

    def test_unsigned_github_event_header_cannot_change_route(self):
        source = self.make_source(provider="github")
        EventRoute.objects.create(
            source=source, endpoint=self.endpoint, event_pattern="github.event"
        )
        raw = b'{"action":"opened","repository":{"id":123}}'
        signed = self.sign(source, raw)
        reply = self.client.post(
            f"/ingest/v1/{source.id}/",
            raw,
            content_type="application/json",
            HTTP_X_GITHUB_EVENT="push",
            **signed,
        )
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.data["event_type"], "github.event")

    def test_redispatch_does_not_repeat_destinations_after_event_pruning(self):
        source = self.make_source()
        EventRoute.objects.create(
            source=source, endpoint=self.endpoint, event_pattern="*"
        )
        EventRoute.objects.create(
            source=source, endpoint=self.second_endpoint, event_pattern="*"
        )
        received = self.ingest(source, {"id": "retained-1", "type": "order.created"})
        self.assertEqual(received.status_code, 200)
        self.assertEqual(received.data["routed"], 2)
        message = IncomingMessage.objects.get(pk=received.data["id"])
        old = timezone.now() - timedelta(days=65)
        previously_delivered = Event.objects.get(endpoint=self.endpoint)
        still_pending = Event.objects.get(endpoint=self.second_endpoint)
        Event.objects.filter(id=previously_delivered.id).update(
            status=Event.Status.DELIVERED, created_at=old
        )
        Event.objects.filter(id=still_pending.id).update(created_at=old)
        IncomingMessage.objects.filter(pk=message.id).update(created_at=old)

        call_command("prune_webhook_data", days=30)
        call_command("prune_inbound_messages", days=30, receipt_days=365)
        self.assertFalse(Event.objects.filter(pk=previously_delivered.id).exists())
        self.assertTrue(Event.objects.filter(pk=still_pending.id).exists())
        self.assertTrue(IncomingMessage.objects.filter(pk=message.id).exists())
        self.assertEqual(
            IncomingRouteReceipt.objects.filter(message=message).count(), 2
        )

        retried = self.client.post(
            f"/api/v1/inbound-events/{message.id}/redispatch/",
            {},
            format="json",
            **self.auth,
        )
        self.assertEqual(retried.status_code, 200)
        self.assertTrue(retried.data["duplicate"])
        self.assertEqual(retried.data["routed"], 2)
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(IncomingRouteReceipt.objects.count(), 2)

    def test_plaintext_with_ciphertext_prefix_is_always_encrypted(self):
        """A credential's text must never bypass encryption by spoofing its prefix."""
        supplied = "enc:v1:this-is-a-raw-provider-key"
        source = self.make_source(secret=supplied)
        self.assertNotEqual(source.signing_secret, supplied)
        self.assertEqual(source.get_signing_secret(), supplied)

        source.refresh_from_db()
        source.reference_path = "context.id"
        source.save(update_fields=["reference_path"])
        source.refresh_from_db()
        self.assertEqual(source.get_signing_secret(), supplied)

        new_secret = "enc:v1:rotated-raw-key"
        source.signing_secret = new_secret
        source.save(update_fields=["signing_secret"])
        source.refresh_from_db()
        self.assertNotEqual(source.signing_secret, new_secret)
        self.assertEqual(source.get_signing_secret(), new_secret)

    def test_migration_restores_receipts_from_legacy_messages(self):
        """A pre-0002 message stays idempotent after the receipt backfill."""
        from importlib import import_module
        from types import SimpleNamespace

        from django.apps import apps
        from django.db import connection

        source = self.make_source()
        first = self.ingest(source, {"id": "pre-migration", "type": "test.event"})
        self.assertEqual(first.status_code, 200)
        message = IncomingMessage.objects.get(pk=first.data["id"])
        IncomingReceipt.objects.filter(source=source).delete()

        migration = import_module(
            "apps.ingress.migrations.0002_source_secret_ciphertext_and_receipts"
        )
        migration.backfill_incoming_replay_receipts(
            apps, SimpleNamespace(connection=connection)
        )
        receipt = IncomingReceipt.objects.get(source=source)
        self.assertEqual(receipt.original_message_id, message.id)
        self.assertEqual(receipt.content_hash, message.content_hash)
        self.assertEqual(receipt.route_count, message.route_count)

        repeated = self.ingest(source, {"id": "pre-migration", "type": "test.event"})
        self.assertEqual(repeated.status_code, 200)
        self.assertTrue(repeated.data["duplicate"])
        self.assertEqual(IncomingMessage.objects.filter(source=source).count(), 1)

    def test_custom_source_rotation_rejects_weak_caller_chosen_secret(self):
        source = self.make_source()
        previous = source.get_signing_secret()
        response = self.client.post(
            f"/api/v1/sources/{source.id}/rotate-secret/",
            {"signing_secret": "weak"},
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("signing_secret", response.data)
        source.refresh_from_db()
        self.assertEqual(source.get_signing_secret(), previous)

    def test_source_secret_rotation_rejects_previous_sender_signature(self):
        source = self.make_source()
        previous = source.get_signing_secret()
        reply = self.client.post(
            f"/api/v1/sources/{source.id}/rotate-secret/",
            {},
            format="json",
            **self.auth,
        )
        self.assertEqual(reply.status_code, 200)
        self.assertNotEqual(reply.data["signing_secret"], previous)
        source.refresh_from_db()
        self.assertEqual(
            self.ingest(source, {"id": "fresh", "type": "example"}).status_code, 200
        )
        raw = b'{"id":"old","type":"example"}'
        signature = hmac.new(previous.encode(), raw, hashlib.sha256).hexdigest()
        stale = self.client.post(
            f"/ingest/v1/{source.id}/",
            raw,
            content_type="application/json",
            HTTP_X_WEBHOOK_SIGNATURE=f"sha256={signature}",
        )
        self.assertEqual(stale.status_code, 401)

    def test_route_registration_accepts_default_wildcard(self):
        source = self.make_source()
        created = self.client.post(
            "/api/v1/routes/",
            {"source": str(source.id), "endpoint": str(self.endpoint.id)},
            format="json",
            **self.auth,
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["event_pattern"], "*")

    def test_unsigned_delivery_id_header_cannot_bypass_custom_dedup(self):
        source = self.make_source()
        raw = b'{"type":"no.id"}'
        signed = self.sign(source, raw)
        first = self.client.post(
            f"/ingest/v1/{source.id}/",
            raw,
            content_type="application/json",
            HTTP_X_WEBHOOK_ID="header-1",
            **signed,
        )
        replay = self.client.post(
            f"/ingest/v1/{source.id}/",
            raw,
            content_type="application/json",
            HTTP_X_WEBHOOK_ID="header-2",
            **signed,
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(replay.status_code, 200)
        self.assertTrue(replay.data["duplicate"])
        self.assertEqual(IncomingMessage.objects.count(), 1)

    def test_unsigned_github_delivery_header_cannot_bypass_dedup(self):
        source = self.make_source(provider="github")
        raw = b'{"ref":"refs/heads/main"}'
        signed = self.sign(source, raw)
        a = self.client.post(
            f"/ingest/v1/{source.id}/",
            raw,
            content_type="application/json",
            HTTP_X_GITHUB_EVENT="push",
            HTTP_X_GITHUB_DELIVERY="one",
            **signed,
        )
        b = self.client.post(
            f"/ingest/v1/{source.id}/",
            raw,
            content_type="application/json",
            HTTP_X_GITHUB_EVENT="push",
            HTTP_X_GITHUB_DELIVERY="two",
            **signed,
        )
        self.assertEqual(a.status_code, 200)
        self.assertTrue(b.data["duplicate"])
        self.assertEqual(IncomingMessage.objects.count(), 1)

    def test_stats_are_scoped_to_project_and_count_unrouted(self):
        source = self.make_source()
        self.ingest(source, {"id": "abc", "type": "ignored"})
        own = self.client.get("/api/v1/ingress-stats/", **self.auth)
        other = self.client.get("/api/v1/ingress-stats/", **self.other_auth)
        self.assertEqual(own.status_code, 200)
        self.assertEqual(own.data["sources"], 1)
        self.assertEqual(own.data["received"], 1)
        self.assertEqual(own.data["unrouted"], 1)
        self.assertEqual(own.data["outbound_deliveries"], 0)
        self.assertEqual(other.status_code, 200)
        self.assertEqual(other.data["received"], 0)


@override_settings(WEBHOOK_INGRESS_ENABLED=False)
class DisabledInboundGatewayTests(APITestCase):
    def test_disabled_gateway_returns_not_found(self):
        self.assertEqual(self.client.get("/api/v1/sources/").status_code, 404)
        self.assertEqual(
            self.client.post(
                "/ingest/v1/00000000-0000-0000-0000-000000000001/",
                b"{}",
                content_type="application/json",
            ).status_code,
            404,
        )
