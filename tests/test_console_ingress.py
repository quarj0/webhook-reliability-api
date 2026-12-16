"""Session dashboard ingress onboarding, CSRF and tenant isolation."""

import time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.controlplane.mfa import _totp, check_code, start_enrollment
from apps.controlplane.models import AccountMembership
from apps.ingress.models import (
    EndpointDeliveryContract,
    EventRoute,
    IncomingSource,
    ReferenceBinding,
)
from apps.webhooks.models import Account, Endpoint, Project

User = get_user_model()


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
)
class DashboardIngressTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(
            name="Account A", slug="account-ingress-a"
        )
        self.project = Project.objects.create(
            account=self.account, name="Production", slug="production"
        )
        self.owner = User.objects.create_user(
            username="owner@sample.test", email="owner@sample.test", password=None
        )
        AccountMembership.objects.create(
            account=self.account, user=self.owner, role=AccountMembership.Role.OWNER
        )
        self.destination = Endpoint.objects.create(
            project=self.project, name="Website A", url="https://app.example/hooks"
        )
        _, secret = start_enrollment(self.owner)
        codes = check_code(
            self.owner, _totp(secret, int(time.time()) // 30), enrolling=True
        )
        self.client.force_login(self.owner)
        pending = self.client.get("/app/", secure=True)
        self.assertEqual(pending.status_code, 302)
        step_up = self.client.post("/app/mfa/", {"code": codes[0]}, secure=True)
        self.assertEqual(step_up.status_code, 302)

    def test_can_connect_source_and_assign_reference_to_one_destination(self):
        created = self.client.post(
            reverse("console-source-create"),
            {
                "project_id": str(self.project.id),
                "name": "Business account",
                "provider": "paystack",
                "routing": "reference",
                "signing_secret": "secret-from-provider",
            },
        )
        self.assertEqual(created.status_code, 302)
        source = IncomingSource.objects.get()
        self.assertNotIn("secret-from-provider", source.signing_secret)
        self.assertEqual(source.get_signing_secret(), "secret-from-provider")
        self.assertIn(
            str(source.id), self.client.get(reverse("console")).content.decode()
        )

        assigned = self.client.post(
            reverse("console-binding-create"),
            {
                "project_id": str(self.project.id),
                "source_id": str(source.id),
                "endpoint_id": str(self.destination.id),
                "reference": "order-a-004",
            },
        )
        self.assertEqual(assigned.status_code, 302)
        self.assertEqual(
            ReferenceBinding.objects.get(source=source).endpoint_id, self.destination.id
        )

    def test_shopify_console_displays_go_url_and_blocks_legacy_secret_writes(self):
        secret = "fixture-only-shopify-signing-secret"
        source_data = {
            "project_id": str(self.project.id),
            "name": "Shopify fixture",
            "provider": "shopify",
            "routing": "rules",
            "signing_secret": secret,
        }
        denied = self.client.post(reverse("console-source-create"), source_data)
        self.assertContains(denied, "Set up Shopify in the Go dashboard.")
        self.assertFalse(IncomingSource.objects.exists())

        source = IncomingSource.objects.create(
            project=self.project, name="Shopify fixture",
            provider="shopify", routing="rules", signing_secret=secret,
        )
        legacy_source = IncomingSource.objects.create(
            project=self.project, name="Legacy fixture",
            provider="custom", routing="rules", signing_secret="fixture-only-custom-secret",
        )
        with self.settings(
            GO_DASHBOARD_PROJECT_ID=str(self.project.pk),
            GO_INBOUND_ORIGIN="https://go-fixture.example.test",
        ):
            console = self.client.get(reverse("console"))
            self.assertContains(console, f"https://go-fixture.example.test/ingest/v2/{source.pk}/")
            self.assertNotContains(console, f"http://testserver/ingest/v1/{legacy_source.pk}/")
            self.assertNotContains(console, f"http://testserver/ingest/v2/{legacy_source.pk}/")
            self.assertNotContains(console, f"http://testserver/ingest/v2/{source.pk}/")
        self.assertContains(self.client.get(reverse("console")), "Go ingress URL unavailable.")
        rotation = self.client.post(reverse("console-source-secret"), {
            "project_id": str(self.project.id), "source_id": str(source.id),
            "signing_secret": "alternate-fixture-shopify-secret",
        })
        self.assertEqual(rotation.status_code, 404)
        source.refresh_from_db()
        self.assertEqual(source.get_signing_secret(), secret)

    def test_console_creates_managed_provider_with_default_route(self):
        with self.settings(
            GO_DASHBOARD_PROJECT_ID=str(self.project.pk),
            GO_INBOUND_ORIGIN="https://go-fixture.example.test",
        ):
            response = self.client.post(reverse("console-source-create"), {
                "project_id": str(self.project.pk), "name": "GitHub fixture",
                "provider": "github", "routing": "rules",
                "signing_secret": "fixture-only-provider-secret",
                "default_destination": str(self.destination.pk),
            })
            self.assertEqual(response.status_code, 302)
            source = IncomingSource.objects.get()
            self.assertTrue(source.go_managed)
            self.assertTrue(EventRoute.objects.filter(
                source=source, endpoint=self.destination,
            ).exists())
            dashboard = self.client.get(reverse("console"))
            self.assertContains(
                dashboard, f"https://go-fixture.example.test/ingest/v2/{source.pk}/",
            )

    def test_stripe_source_can_be_created_disabled_before_whsec_exists(self):
        response = self.client.post(
            reverse("console-source-create"),
            {
                "project_id": str(self.project.id),
                "name": "Stripe checkout",
                "provider": "stripe",
                "routing": "rules",
                "default_destination": str(self.destination.id),
            },
        )
        self.assertEqual(response.status_code, 302)
        source = IncomingSource.objects.get()
        self.assertFalse(source.is_active)
        self.assertTrue(source.signing_secret.startswith("enc:v1:"))
        self.assertTrue(
            EventRoute.objects.filter(source=source, endpoint=self.destination).exists()
        )
        dashboard = self.client.get(reverse("console"))
        self.assertContains(dashboard, str(source.id))
        self.assertContains(dashboard, "Finish setup: enter provider signing secret")
        self.assertNotContains(dashboard, source.get_signing_secret())

        activated = self.client.post(
            reverse("console-source-secret"),
            {
                "project_id": str(self.project.id),
                "source_id": str(source.id),
                "signing_secret": "whsec_test_endpoint_secret",
            },
        )
        self.assertEqual(activated.status_code, 302)
        source.refresh_from_db()
        self.assertTrue(source.is_active)
        self.assertEqual(source.get_signing_secret(), "whsec_test_endpoint_secret")
        self.assertNotIn(
            "whsec_test_endpoint_secret",
            self.client.get(reverse("console")).content.decode(),
        )

    @override_settings(DEBUG=False)
    def test_provider_secret_is_redacted_from_exception_request_data(self):
        from unittest.mock import patch

        from django.core.signals import got_request_exception
        from django.views.debug import SafeExceptionReporterFilter

        source = IncomingSource.objects.create(
            project=self.project,
            name="Stripe incoming",
            provider="stripe",
            signing_secret="placeholder",
            is_active=False,
        )
        captured_requests = []

        def capture_request(sender, request, **kwargs):
            captured_requests.append(request)

        got_request_exception.connect(capture_request, weak=False)
        prior_setting = self.client.raise_request_exception
        self.client.raise_request_exception = False
        try:
            with patch.object(
                IncomingSource, "save", side_effect=RuntimeError("db failure")
            ):
                response = self.client.post(
                    reverse("console-source-secret"),
                    {
                        "project_id": str(self.project.id),
                        "source_id": str(source.id),
                        "signing_secret": "whsec_super_private_example",
                    },
                )
        finally:
            self.client.raise_request_exception = prior_setting
            got_request_exception.disconnect(capture_request)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(len(captured_requests), 1)
        request = captured_requests[0]
        self.assertEqual(request.sensitive_post_parameters, ("signing_secret",))
        visible = str(SafeExceptionReporterFilter().get_post_parameters(request))
        self.assertNotIn("whsec_super_private_example", visible)

    def test_source_secret_rejects_invalid_values_and_other_projects(self):
        source = IncomingSource.objects.create(
            project=self.project,
            name="Stripe incoming",
            provider="stripe",
            routing="rules",
            signing_secret="placeholder",
            is_active=False,
        )
        bad = self.client.post(
            reverse("console-source-secret"),
            {
                "project_id": str(self.project.id),
                "source_id": str(source.id),
                "signing_secret": "sk_test_not_a_webhook_secret",
            },
        )
        self.assertEqual(bad.status_code, 200)
        source.refresh_from_db()
        self.assertFalse(source.is_active)
        self.assertEqual(source.get_signing_secret(), "placeholder")
        self.assertContains(bad, "starts with whsec_")

        account_b = Account.objects.create(name="Other owner", slug="other-owner-b")
        other_project = Project.objects.create(
            account=account_b, name="Staging", slug="staging-b"
        )
        other_source = IncomingSource.objects.create(
            project=other_project,
            name="Another tenant",
            provider="stripe",
            signing_secret="another-secret",
            is_active=False,
        )
        forbidden = self.client.post(
            reverse("console-source-secret"),
            {
                "project_id": str(self.project.id),
                "source_id": str(other_source.id),
                "signing_secret": "whsec_new",
            },
        )
        self.assertEqual(forbidden.status_code, 404)
        other_source.refresh_from_db()
        self.assertEqual(other_source.get_signing_secret(), "another-secret")
        self.assertFalse(other_source.is_active)

    def test_basic_setup_creates_catchall_route_in_one_submit(self):
        response = self.client.post(
            reverse("console-source-create"),
            {
                "project_id": str(self.project.id),
                "name": "Orders source",
                "provider": "custom",
                "routing": "rules",
                "default_destination": str(self.destination.id),
            },
        )
        self.assertEqual(response.status_code, 200)
        source = IncomingSource.objects.get()
        self.assertTrue(source.signing_secret.startswith("enc:v1:"))
        self.assertContains(response, "Custom source signing secret")
        route = EventRoute.objects.get(source=source)
        self.assertEqual(route.endpoint_id, self.destination.id)
        self.assertEqual(route.event_pattern, "*")

    def test_event_rules_and_duplicate_bindings_are_restricted(self):
        source = IncomingSource.objects.create(
            project=self.project,
            name="Custom",
            provider="custom",
            routing="rules",
            signing_secret="long-secret-string",
        )
        response = self.client.post(
            reverse("console-route-create"),
            {
                "project_id": str(self.project.id),
                "source_id": str(source.id),
                "endpoint_id": str(self.destination.id),
                "event_pattern": "order.*",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(EventRoute.objects.get().event_pattern, "order.*")

    def test_cannot_assign_another_tenants_destination(self):
        source = IncomingSource.objects.create(
            project=self.project,
            name="Business",
            provider="paystack",
            routing="reference",
            signing_secret="merchant-secret",
        )
        account_b = Account.objects.create(name="B", slug="account-ingress-b")
        project_b = Project.objects.create(account=account_b, name="B", slug="b")
        destination_b = Endpoint.objects.create(
            project=project_b, name="Private", url="https://elsewhere.test/hook"
        )
        response = self.client.post(
            reverse("console-binding-create"),
            {
                "project_id": str(self.project.id),
                "source_id": str(source.id),
                "endpoint_id": str(destination_b.id),
                "reference": "order-1",
            },
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(ReferenceBinding.objects.exists())

    def test_invalid_destination_id_fails_safely(self):
        reply = self.client.post(
            reverse("console-source-create"),
            {
                "project_id": str(self.project.id),
                "name": "Example",
                "provider": "custom",
                "routing": "rules",
                "default_destination": "not-a-uuid",
            },
        )
        self.assertEqual(reply.status_code, 404)
        self.assertFalse(IncomingSource.objects.exists())

    def test_console_issues_one_time_app_registration_key(self):
        source = IncomingSource.objects.create(
            project=self.project,
            name="Shared sender",
            provider="custom",
            routing="reference",
            signing_secret="source-secret",
        )
        response = self.client.post(
            reverse("console-reg-key-create"),
            {
                "project_id": str(self.project.id),
                "source_id": str(source.id),
                "endpoint_id": str(self.destination.id),
                "name": "Voting application",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Destination registration key")
        from apps.ingress.models import ReferenceRegistrationKey

        key = ReferenceRegistrationKey.objects.get()
        self.assertContains(response, key.prefix)
        follow_up = self.client.get(reverse("console"))
        self.assertContains(follow_up, key.masked_key)
        self.assertNotContains(follow_up, key.key_hash)
        import re

        match = re.search(
            r"whrr_[0-9a-f]{16}_[A-Za-z0-9_-]{35,}",
            response.content.decode(),
        )
        self.assertIsNotNone(match)
        self.assertNotContains(follow_up, match.group(0))

        revoked = self.client.post(
            reverse("console-reg-key-revoke"),
            {
                "project_id": str(self.project.id),
                "key_id": str(key.id),
            },
        )
        self.assertEqual(revoked.status_code, 302)
        key.refresh_from_db()
        self.assertFalse(key.is_active)

    def test_configure_existing_destination_without_learning_a_new_api(self):
        response = self.client.post(
            reverse("console-destination-delivery"),
            {
                "project_id": str(self.project.id),
                "endpoint_id": str(self.destination.id),
                "payload_format": "mapped",
                "field_map": '{"subscription.ref":"payload.data.reference"}',
                "auth_mode": "bearer",
                "credential": "super-private-receiver-token",
            },
        )
        self.assertEqual(response.status_code, 302)
        contract = EndpointDeliveryContract.objects.get(endpoint=self.destination)
        self.assertEqual(contract.payload_format, "mapped")
        self.assertEqual(
            contract.field_map["subscription.ref"], "payload.data.reference"
        )
        self.assertEqual(contract.get_credential(), "super-private-receiver-token")
        dashboard = self.client.get(reverse("console"))
        self.assertContains(dashboard, "Custom JSON field mapping")
        self.assertNotContains(dashboard, "super-private-receiver-token")
        self.assertNotContains(dashboard, contract.credential_ciphertext)

    def test_destination_contract_rejects_cross_tenant_and_bad_mapping(self):
        outside = Account.objects.create(name="Other", slug="other-contract-dashboard")
        project = Project.objects.create(
            account=outside, name="Other", slug="other-contract"
        )
        endpoint = Endpoint.objects.create(
            project=project, name="Other", url="https://other.example/hooks"
        )
        unrelated = self.client.post(
            reverse("console-destination-delivery"),
            {
                "project_id": str(self.project.id),
                "endpoint_id": str(endpoint.id),
                "payload_format": "raw",
            },
        )
        self.assertEqual(unrelated.status_code, 404)
        self.assertFalse(EndpointDeliveryContract.objects.exists())

        invalid = self.client.post(
            reverse("console-destination-delivery"),
            {
                "project_id": str(self.project.id),
                "endpoint_id": str(self.destination.id),
                "payload_format": "mapped",
                "field_map": '{"__proto__.value":"payload.data.reference"}',
            },
        )
        self.assertEqual(invalid.status_code, 200)
        self.assertContains(invalid, "unsupported components")
        self.assertFalse(EndpointDeliveryContract.objects.exists())

    def test_dashboard_never_displays_the_provider_secret(self):
        IncomingSource.objects.create(
            project=self.project,
            name="Merchant",
            provider="paystack",
            routing="reference",
            signing_secret="high-value-production-key",
        )
        response = self.client.get(reverse("console"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "high-value-production-key")
        self.assertContains(response, "Connections")

    def test_console_does_not_advertise_ingress_for_unmanaged_project(self):
        unmanaged_project = Project.objects.create(
            account=self.account, name="Legacy project", slug="legacy-project",
        )
        source = IncomingSource.objects.create(
            project=unmanaged_project,
            name="Legacy custom source",
            provider="custom",
            routing="rules",
            signing_secret="fixture-only-unmanaged-secret",
            go_managed=False,
        )
        with self.settings(
            GO_DASHBOARD_PROJECT_ID=str(self.project.pk),
            GO_INBOUND_ORIGIN="https://go-fixture.example.test",
        ):
            response = self.client.get(
                reverse("console"), {"project": str(unmanaged_project.pk)}
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["sources"][0].ingest_url, "")
        self.assertNotContains(response, f"/ingest/v1/{source.pk}/")
        self.assertNotContains(response, f"/ingest/v2/{source.pk}/")

    def test_console_builds_canonical_v2_url_from_legacy_go_origin(self):
        source = IncomingSource.objects.create(
            project=self.project,
            name="Shopify canonical origin",
            provider="shopify",
            routing="rules",
            signing_secret="fixture-only-shopify-secret",
            is_active=False,
        )
        with self.settings(
            GO_DASHBOARD_PROJECT_ID=str(self.project.pk),
            GO_INBOUND_ORIGIN="https://go-fixture.example.test/go",
        ), patch(
            "apps.ingress.control_api._managed_ingress_reachable",
            return_value=True,
        ):
            response = self.client.get(reverse("console"))
        self.assertEqual(response.status_code, 200)
        row = next(item for item in response.context["sources"] if item.pk == source.pk)
        self.assertEqual(
            row.ingest_url,
            f"https://go-fixture.example.test/ingest/v2/{source.pk}/",
        )
        self.assertNotIn("/go/ingest/v2/", row.ingest_url)
