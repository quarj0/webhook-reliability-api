import hashlib
import hmac
import json
import time

from django.test import override_settings
from rest_framework.test import APITestCase

from apps.ingress.models import (
    EventRoute,
    IncomingSource,
    ReferenceBinding,
)
from apps.webhooks.models import Account, APIKey, Endpoint, Project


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
        self.assertEqual(created.data["ingest_url"], "")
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

    def test_managed_provider_creation_returns_go_url(self):
        with self.settings(
            GO_DASHBOARD_PROJECT_ID=str(self.project.pk),
            GO_INBOUND_ORIGIN="https://go-fixture.example.test",
        ):
            for provider in ("stripe", "github", "paystack"):
                with self.subTest(provider=provider):
                    secret = "whsec_fixture-signing-secret"
                    response = self.client.post(
                        "/api/v1/sources/",
                        {
                            "name": provider, "provider": provider,
                            "routing": "rules", "signing_secret": secret,
                        },
                        format="json", **self.auth,
                    )
                    self.assertEqual(response.status_code, 201, response.data)
                    source = IncomingSource.objects.get(pk=response.data["id"])
                    self.assertTrue(source.go_managed)
                    self.assertEqual(
                        response.data["ingest_url"],
                        f"https://go-fixture.example.test/ingest/v2/{source.pk}/",
                    )
                    self.assertNotIn("signing_secret", response.data)
                    # Reuse the fixture's available source slot rather than
                    # exceeding its plan cap while testing unrelated providers.
                    disabled = self.client.patch(
                        f"/api/v1/sources/{source.pk}/",
                        {"is_active": False}, format="json", **self.auth,
                    )
                    self.assertEqual(disabled.status_code, 200, disabled.data)
                    source.refresh_from_db()
                    self.assertFalse(source.is_active)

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






    def test_signing_secret_is_encrypted_and_bound_to_source_id(self):
        source = self.make_source(secret="provider-secret-only-in-runtime")
        self.assertTrue(source.signing_secret.startswith("enc:v1:"))
        self.assertNotIn("provider-secret", source.signing_secret)
        self.assertEqual(source.get_signing_secret(), "provider-secret-only-in-runtime")
        other = self.make_source(secret="another-provider-secret")
        from apps.ingress.secrets import decrypt_secret

        with self.assertRaises(ValueError):
            decrypt_secret(source.signing_secret, other.id)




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
