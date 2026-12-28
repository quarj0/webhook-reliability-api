"""Exercises real owner/share scope; no payment provider may be called."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.capacity_quote import capacity_catalog, capacity_selection, catalog_revision
from apps.billing.models import WorkspaceEnterpriseContract
from apps.controlplane.base import _issue_control_token
from apps.controlplane.models import AccountMembership, BillingRecord, ProjectSubscription, UserMFA
from apps.controlplane.passwordless import verified_user
from apps.ingress import models as testing_models
from apps.security.mfa import _encrypt
from apps.security.models import WorkspaceSAMLBinding
from apps.security.saml_login import _issue_scoped_token
from apps.webhooks.models import Project
from tests import test_saml_workspace_login as saml_fixture
from tests.enterprise_fixtures import enterprise_contract
from tests.project_fixtures import create_test_project


def _path(project, kind="capacity-quotes/"):
    return f"/control/v2/projects/{project.pk}/billing/{kind}"


def _client(user):
    UserMFA.objects.get_or_create(
        user=user,
        defaults={
            "encrypted_secret": _encrypt("ABCDEFGHIJKLMNOPABCDEFGHIJKLMNOP"),
            "confirmed_at": timezone.now(),
        },
    )
    _, raw = _issue_control_token(user, mfa_verified=True)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    return client


@override_settings(
    WEBHOOK_FREE_LOG_RETENTION_DAYS=7,
    WEBHOOK_EVENT_RETENTION_DAYS=30,
    WEBHOOK_TEAM_LOG_RETENTION_DAYS=90,
    HOOKSTRIDE_FREE_ACTIVE_DESTINATION_LIMIT=None,
    HOOKSTRIDE_FLEX_ACTIVE_DESTINATION_LIMIT=None,
    HOOKSTRIDE_TEAM_ACTIVE_DESTINATION_LIMIT=None,
    HOOKSTRIDE_TEAM_ACTIVE_PROJECT_LIMIT=None,
    HOOKSTRIDE_FLEX_ACTIVE_PROJECT_LIMIT=None,
)
class BillingCapacityQuoteTests(TestCase):
    def setUp(self):
        self.owner = verified_user(
            email="capacity-owner@example.invalid",
            workspace_name="Capacity fixture",
        )
        self.project = create_test_project(self.owner)
        self.client = _client(self.owner)
        for method in ("get", "post"):
            denied_provider = patch(
                f"apps.billing.views.httpx.{method}", side_effect=AssertionError
            )
            denied_provider.start()
            self.addCleanup(denied_provider.stop)

    def post(self, data, *, client=None, project=None, kind="capacity-quotes/"):
        return (client or self.client).post(
            _path(project or self.project, kind),
            data,
            format="json",
            secure=True,
        )

    def test_custom_features_and_audit_are_scoped_and_revocable(self):
        from apps.billing.workspace_entitlements import (
            commercial_plan,
            feature_tier,
            plan_feature_available,
        )
        from apps.controlplane.models import WorkspaceAuditEvent

        workspace = self.project.account_id
        path = _path(self.project, "audit-export/")
        self.assertEqual(self.client.get(path, secure=True).status_code, 403)
        now = timezone.now()
        contract = WorkspaceEnterpriseContract.objects.create(
            workspace_id=workspace, reference="custom-scope",
            valid_from=now - timedelta(days=1), valid_until=now + timedelta(days=1),
        )
        self.assertEqual(commercial_plan(workspace), "custom")
        self.assertEqual(feature_tier(workspace), "team")
        self.assertTrue(plan_feature_available(workspace, "advanced_analytics"))
        WorkspaceAuditEvent.objects.create(
            account_id=workspace, action="test.action", metadata={"private": "excluded"},
        )
        result = self.client.get(path, secure=True)
        self.assertEqual(result.status_code, 200)
        self.assertTrue(any(row["action"] == "test.action" for row in result.json()["events"]))
        self.assertNotIn(b"excluded", result.content)
        contract.status = WorkspaceEnterpriseContract.Status.REVOKED
        contract.save()
        self.assertEqual(self.client.get(path, secure=True).status_code, 403)
        self.assertFalse(plan_feature_available(workspace, "advanced_analytics"))

    def test_canonical_capacity_selection_and_verified_quote_are_non_payable(self):
        quote = self.post(
            {
                "resources": {
                    "project_destinations": 4,
                    "workspace_projects": 2,
                    "retention_days": 14,
                }
            },
        )
        self.assertEqual(quote.status_code, 200, quote.data)
        self.assertEqual(quote["Cache-Control"], "private, no-store")
        body = quote.json()
        self.assertEqual(body["standard_fit"], "flex")
        self.assertFalse(body["payment_available"])
        self.assertFalse(body["commercial_review_required"])
        self.assertNotIn("currency", body)
        self.assertNotIn("amount_minor", body)
        self.assertEqual(body["options"][0]["plan_code"], "free")
        self.assertEqual(
            {row["resource"] for row in body["options"][0]["unmet"]},
            {"project_destinations", "workspace_projects", "retention_days"},
        )
        verified = self.post({"quote": body["quote"]}, kind="capacity-quotes/verify/")
        self.assertEqual(verified.status_code, 200, verified.data)
        self.assertEqual(
            verified.json(), {key: value for key, value in body.items() if key != "quote"}
        )
        self.assertEqual(BillingRecord.objects.count(), 0)
        entitlement = self.client.get(_path(self.project, "commercial-entitlements/"), secure=True)
        self.assertEqual(entitlement.json()["resource_plan"], "free")
        self.assertFalse(entitlement.json()["enterprise_contract"]["approved"])

    def test_plan_security_feature_fit_and_signed_readback(self):
        for required, expected in ((["mtls"], "flex"), (["saml_sso"], "team"),
                                   (["mtls", "saml_sso"], "team")):
            with self.subTest(required=required):
                reply = self.post({"enterprise_features": required})
                self.assertEqual(reply.status_code, 200, reply.data)
                body = reply.json()
                self.assertEqual(body["lowest_standard_resource_fit"], "free")
                self.assertEqual(body["standard_fit"], expected)
                self.assertFalse(body["commercial_review_required"])
                self.assertFalse(body["payment_available"])
                self.assertFalse(body["options"][0]["feature_fit"])
                self.assertEqual(body["options"][0]["unmet_features"], sorted(required))
                verified = self.post({"quote": body["quote"]}, kind="capacity-quotes/verify/")
                self.assertEqual(verified.status_code, 200, verified.data)
                self.assertEqual(
                    verified.json(), {key: value for key, value in body.items() if key != "quote"}
                )
        security_with_capacity = self.post({
            "resources": {"retention_days": 90}, "enterprise_features": ["mtls"]
        }).json()
        self.assertEqual(security_with_capacity["standard_fit"], "team")
        self.assertEqual(BillingRecord.objects.count(), 0)

    def test_commercial_read_uses_actual_paid_authority_separately_from_proposal(self):
        path = _path(self.project, "commercial-entitlements/")
        def get():
            return self.client.get(path, secure=True).json()["security_entitlements"]
        self.assertFalse(get()["mtls"]["included"])
        self.assertFalse(get()["saml_sso"]["included"])
        sub, _ = ProjectSubscription.objects.update_or_create(
            project=self.project,
            defaults={
                "provider": ProjectSubscription.Provider.DIRECT,
                "status": ProjectSubscription.Status.ACTIVE,
                "plan_code": "flex",
                "current_period_end": None,
            },
        )
        self.assertEqual(get()["mtls"]["standard_plan"], "flex")
        self.assertFalse(get()["saml_sso"]["included"])
        expiry = timezone.now() + timedelta(days=30)
        ProjectSubscription.objects.filter(pk=sub.pk).update(
            plan_code="team", current_period_end=expiry,
        )
        team = get()
        self.assertEqual(team["mtls"]["standard_plan"], "team")
        self.assertEqual(team["saml_sso"]["standard_plan"], "team")
        self.assertTrue(team["saml_sso"]["standard_valid_until"])
        sibling = Project.objects.create(account=self.project.account, name="Second", slug="second")
        Project.objects.filter(pk=self.project.pk).update(is_active=False)
        archived_backing = self.client.get(
            _path(sibling, "commercial-entitlements/"), secure=True,
        )
        self.assertEqual(archived_backing.status_code, 200, archived_backing.data)
        self.assertTrue(archived_backing.json()["security_entitlements"]["saml_sso"]["included"])
        self.assertEqual(self.client.get(path, secure=True).status_code, 404)
        Project.objects.filter(pk=self.project.pk).update(is_active=True)
        ProjectSubscription.objects.filter(pk=sub.pk).update(
            current_period_end=timezone.now() - timedelta(seconds=1),
        )
        self.assertFalse(get()["mtls"]["included"])
        self.assertFalse(get()["saml_sso"]["included"])
        agreement = enterprise_contract(self.project.account)
        custom = get()
        self.assertTrue(custom["mtls"]["custom_contract"])
        self.assertTrue(custom["saml_sso"]["custom_contract"])
        self.assertIsNone(custom["saml_sso"]["standard_plan"])
        agreement.status = WorkspaceEnterpriseContract.Status.REVOKED
        agreement.save(update_fields=["status"])
        self.assertFalse(get()["mtls"]["included"])
        self.assertFalse(get()["saml_sso"]["included"])
        self.assertEqual(BillingRecord.objects.count(), 0)

    def test_package_features_and_contracts_do_not_sell_or_auto_grant_resources(self):
        reply = self.post(
            {"resources": {"project_destinations": 99}, "enterprise_features": ["mtls"]}
        )
        self.assertEqual(reply.status_code, 200, reply.data)
        data = reply.json()
        self.assertIsNone(data["standard_fit"])
        self.assertIsNone(data["lowest_standard_resource_fit"])
        self.assertTrue(data["commercial_review_required"])
        approved = enterprise_contract(self.project.account)
        path = _path(self.project, "commercial-entitlements/")
        active = self.client.get(path, secure=True)
        info = active.json()["enterprise_contract"]
        self.assertEqual(info["features"], ["mtls", "saml_sso"])
        self.assertTrue(info["approved"])
        self.assertIsNone(info["custom_resource_limits"])
        self.assertNotIn(approved.reference, active.content.decode())
        self.assertEqual(active.json()["workspace_projects"], {"active": 1, "limit": 1})
        self.assertFalse(active.json()["payment_available"])
        for status in (
            WorkspaceEnterpriseContract.Status.REVOKED,
            WorkspaceEnterpriseContract.Status.SUPERSEDED,
        ):
            approved.status = status
            approved.save(update_fields=["status"])
            self.assertFalse(
                self.client.get(path, secure=True).json()["enterprise_contract"]["approved"]
            )
        approved.delete()
        enterprise_contract(self.project.account, expired=True)
        self.assertFalse(
            self.client.get(path, secure=True).json()["enterprise_contract"]["approved"]
        )
        self.assertEqual(BillingRecord.objects.count(), 0)

    def test_project_actor_testing_and_canonical_control_path_are_exact(self):
        data = {"resources": {"workspace_projects": 2}}
        quote = self.post(data).json()["quote"]
        member = get_user_model().objects.create_user(
            username="capacity-viewer@example.invalid",
            email="capacity-viewer@example.invalid",
        )
        AccountMembership.objects.create(
            account=self.project.account,
            user=member,
            role=AccountMembership.Role.VIEWER,
        )
        self.assertEqual(self.post(data, client=_client(member)).status_code, 404)
        self.assertEqual(self.post(data, client=APIClient()).status_code, 401)
        sibling = Project.objects.create(
            account=self.project.account, name="Sibling", slug="sibling"
        )
        self.assertEqual(
            self.post(
                {"quote": quote}, project=sibling, kind="capacity-quotes/verify/"
            ).status_code,
            404,
        )
        foreign = verified_user(
            email="capacity-foreign@example.invalid",
            workspace_name="Different fixture",
        )
        foreign_project = create_test_project(foreign)
        self.assertEqual(
            self.post(
                {"quote": quote},
                client=_client(foreign),
                project=foreign_project,
                kind="capacity-quotes/verify/",
            ).status_code,
            404,
        )
        testing = testing_models.TestingWorkspaceProject.objects.create(
            account=self.project.account,
            name="Simulation",
        )
        self.assertEqual(self.post(data, project=testing).status_code, 404)
        self.assertEqual(
            self.client.post(
                _path(self.project).replace("/control/v2/", "/control/v1/"),
                data,
                format="json",
                secure=True,
            ).status_code,
            404,
        )
        AccountMembership.objects.filter(account=self.project.account, user=self.owner).update(
            is_active=False,
        )
        self.assertEqual(
            self.post({"quote": quote}, kind="capacity-quotes/verify/").status_code, 404
        )

    def test_expiry_tampering_policy_drift_and_unknown_inputs_fail_closed(self):
        requirements = {"resources": {"project_destinations": 4}}
        quote = self.post(requirements).json()["quote"]
        wrong_signature = (
            f"{quote[:10]}x{quote[11:]}" if quote[10] != "x" else f"{quote[:10]}y{quote[11:]}"
        )
        self.assertEqual(
            self.post({"quote": wrong_signature}, kind="capacity-quotes/verify/").status_code,
            404,
        )
        with self.settings(HOOKSTRIDE_FLEX_ACTIVE_DESTINATION_LIMIT=3):
            stale = self.post({"quote": quote}, kind="capacity-quotes/verify/")
            self.assertEqual(stale.status_code, 409)
            self.assertEqual(stale.json()["code"], "QUOTE_POLICY_CHANGED")
            self.assertEqual(self.post(requirements).json()["standard_fit"], "team")
        with patch(
            "apps.billing.capacity_quote_api.timezone.now",
            return_value=timezone.now() + timedelta(minutes=16),
        ):
            expired = self.post({"quote": quote}, kind="capacity-quotes/verify/")
            self.assertEqual(expired.status_code, 410)
        for bad in (
            {},
            {"resources": {"requests_per_second": 1000}},
            {"resources": {"project_destinations": 0}},
            {**requirements, "price": 50},
            {"enterprise_features": ["mtls", "mtls"]},
            {"enterprise_features": ["dedicated_region"]},
        ):
            with self.subTest(bad=bad):
                self.assertEqual(self.post(bad).status_code, 400)

    def test_policy_digest_and_selection_are_order_independent_and_clamp_unsafe_overrides(self):
        lhs = {"resources": {"retention_days": 14, "project_sources": 2}}
        rhs = {"resources": {"project_sources": 2, "retention_days": 14}}
        # The response includes an absolute quote expiry; use the same
        # instant to compare policy ordering rather than wall-clock timing.
        instant = timezone.now().replace(microsecond=999999)
        with patch("apps.billing.capacity_quote_api.timezone.now", return_value=instant):
            left = self.post(lhs).json()
            right = self.post(rhs).json()
        self.assertEqual(
            left["expires_at_epoch_seconds"], int((instant + timedelta(minutes=15)).timestamp()),
        )
        self.assertEqual(
            {key: value for key, value in left.items() if key != "quote"},
            {key: value for key, value in right.items() if key != "quote"},
        )
        with self.settings(
            HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False,
            HOOKSTRIDE_FLEX_ACTIVE_DESTINATION_LIMIT=9000,
        ):
            self.assertEqual(capacity_catalog()["flex"]["project_destinations"], 10)
        catalog = capacity_catalog()
        original = catalog_revision(catalog)
        catalog["team"]["retention_days"] = None
        self.assertNotEqual(catalog_revision(catalog), original)
        out = capacity_selection(catalog, resources={"retention_days": 50}, enterprise_features=[])
        self.assertIsNone(out["standard_fit"])
        self.assertEqual(out["options"][-1]["unmet"][0]["reason"], "unverified_policy")


    def test_quote_expiry_tracks_whole_second_boundary_and_rejects_exact_deadline(self):
        requirements = {"resources": {"project_destinations": 4}}
        instant = timezone.now().replace(microsecond=999999)
        crossed = instant + timedelta(microseconds=1)
        with patch("apps.billing.capacity_quote_api.timezone.now", return_value=instant):
            first = self.post(requirements)
        with patch("apps.billing.capacity_quote_api.timezone.now", return_value=crossed):
            second = self.post(requirements)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        expiry = int((instant + timedelta(minutes=15)).timestamp())
        self.assertEqual(first.json()["expires_at_epoch_seconds"], expiry)
        self.assertEqual(second.json()["expires_at_epoch_seconds"], expiry + 1)
        deadline = datetime.fromtimestamp(expiry, tz=UTC)
        with patch(
            "apps.billing.capacity_quote_api.timezone.now",
            return_value=deadline - timedelta(microseconds=1),
        ):
            valid = self.post({"quote": first.json()["quote"]}, kind="capacity-quotes/verify/")
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(valid.json()["expires_at_epoch_seconds"], expiry)
        with patch("apps.billing.capacity_quote_api.timezone.now", return_value=deadline):
            expired = self.post({"quote": first.json()["quote"]}, kind="capacity-quotes/verify/")
        self.assertEqual(expired.status_code, 410)
        self.assertEqual(expired.json()["code"], "QUOTE_EXPIRED")

    def test_pricing_preview_exact_custom_example_and_no_payment_authority(self):
        reply = self.post(
            {
                "plan": "custom",
                "event_units": 3_000_000,
                "workspace_projects": 15,
                "retention_days": 120,
                "delivery_capacity_per_second": 100,
            },
            kind="pricing-preview/",
        )
        self.assertEqual(reply.status_code, 200, reply.data)
        self.assertEqual(reply["Cache-Control"], "private, no-store")
        body = reply.json()
        self.assertEqual(body["amount_cents"], 21250)
        self.assertEqual(body["currency"], "USD")
        self.assertEqual(body["credit_unit_policy_id"], "payload-64kib-v1")
        self.assertEqual(
            sum(line["amount_cents"] for line in body["line_items"]),
            body["amount_cents"],
        )
        self.assertFalse(body["payment_available"])
        self.assertTrue(body["commercial_review_required"])
        verified = self.post({"quote": body["quote"]}, kind="pricing-preview/verify/")
        self.assertEqual(verified.status_code, 200, verified.data)
        self.assertEqual(
            verified.json(), {key: value for key, value in body.items() if key != "quote"}
        )
        # Purpose-separated proofs: pricing never becomes a capacity or checkout grant.
        self.assertEqual(
            self.post({"quote": body["quote"]}, kind="capacity-quotes/verify/").status_code,
            404,
        )
        self.assertEqual(BillingRecord.objects.count(), 0)
        entitlement = self.client.get(
            _path(self.project, "commercial-entitlements/"), secure=True
        )
        self.assertEqual(entitlement.json()["resource_plan"], "free")
        self.assertFalse(entitlement.json()["enterprise_contract"]["approved"])

    def test_custom_included_retention_choices_and_signed_readback(self):
        cases = ((7, 10000), (8, 10000), (89, 10000), (90, 10000), (120, 10750), (360, 16750))
        for days, expected in cases:
            with self.subTest(days=days):
                reply = self.post(
                    {"plan": "custom", "event_units": 1_000_000, "retention_days": days},
                    kind="pricing-preview/",
                )
                self.assertEqual(reply.status_code, 200, reply.data)
                body = reply.json()
                self.assertEqual(body["catalog_version"], "continuity-draft-7")
                self.assertEqual(body["retention_days"], days)
                self.assertEqual(body["amount_cents"], expected)
                self.assertFalse(body["payment_available"])
                verified = self.post({"quote": body["quote"]}, kind="pricing-preview/verify/")
                self.assertEqual(verified.status_code, 200, verified.data)
                self.assertEqual(verified.json()["retention_days"], days)
                self.assertEqual(verified.json()["amount_cents"], expected)
        self.assertEqual(BillingRecord.objects.count(), 0)

    def test_pricing_preview_authority_and_scope_not_identity_alone(self):
        requirements = {"plan": "team", "event_units": 250_000}
        member = get_user_model().objects.create_user(
            username="pricing-viewer@example.invalid",
            email="pricing-viewer@example.invalid",
        )
        AccountMembership.objects.create(
            account=self.project.account,
            user=member,
            role=AccountMembership.Role.VIEWER,
        )
        self.assertEqual(
            self.post(requirements, kind="pricing-preview/", client=_client(member)).status_code,
            404,
        )
        self.assertEqual(
            self.post(requirements, kind="pricing-preview/", client=APIClient()).status_code,
            401,
        )
        body = self.post(requirements, kind="pricing-preview/").json()
        proof = {"quote": body["quote"]}
        sibling = Project.objects.create(
            account=self.project.account, name="Pricing sibling", slug="pricing-sibling"
        )
        self.assertEqual(
            self.post(proof, kind="pricing-preview/verify/", project=sibling).status_code,
            404,
        )
        foreign = verified_user(
            email="pricing-foreign@example.invalid", workspace_name="Different pricing"
        )
        foreign_project = create_test_project(foreign)
        self.assertEqual(
            self.post(
                proof,
                kind="pricing-preview/verify/",
                client=_client(foreign),
                project=foreign_project,
            ).status_code,
            404,
        )
        testing = testing_models.TestingWorkspaceProject.objects.create(
            account=self.project.account, name="Pricing simulation"
        )
        self.assertEqual(
            self.post(requirements, kind="pricing-preview/", project=testing).status_code,
            404,
        )
        AccountMembership.objects.filter(account=self.project.account, user=self.owner).update(
            is_active=False,
        )
        self.assertEqual(self.post(proof, kind="pricing-preview/verify/").status_code, 404)

    def test_pricing_preview_rejects_tampering_expired_and_changed_catalog(self):
        receipt = self.post(
            {"plan": "team", "event_units": 1_000_000}, kind="pricing-preview/"
        ).json()
        token = receipt["quote"]
        wrong = token[:10] + ("x" if token[10] != "x" else "y") + token[11:]
        self.assertEqual(
            self.post({"quote": wrong}, kind="pricing-preview/verify/").status_code, 404
        )
        capacity = self.post({"resources": {"workspace_projects": 2}}).json()["quote"]
        self.assertEqual(
            self.post({"quote": capacity}, kind="pricing-preview/verify/").status_code, 404
        )
        with patch(
            "apps.billing.pricing_preview_api.pricing_catalog_revision", return_value="b" * 64
        ):
            reply = self.post({"quote": token}, kind="pricing-preview/verify/")
            self.assertEqual(reply.status_code, 409)
            self.assertEqual(reply.json()["code"], "QUOTE_POLICY_CHANGED")
        with patch(
            "apps.billing.pricing_preview_api.timezone.now",
            return_value=timezone.now() + timedelta(minutes=16),
        ):
            reply = self.post({"quote": token}, kind="pricing-preview/verify/")
            self.assertEqual(reply.status_code, 410)
            self.assertEqual(reply.json()["code"], "QUOTE_EXPIRED")
        with patch("apps.billing.pricing_preview_api.PRICING_SCHEMA_VERSION", 2):
            reply = self.post({"quote": token}, kind="pricing-preview/verify/")
            self.assertEqual(reply.status_code, 409)
            self.assertEqual(reply.json()["code"], "QUOTE_VERSION_RETIRED")

    def test_pricing_preview_never_accepts_client_price_or_noninteger_quantities(self):
        for data in (
            {"plan": "team", "event_units": True},
            {"plan": "team", "event_units": "250000"},
            {"plan": "team", "event_units": 250_000.0},
            {"plan": "team", "event_units": -1},
            {"plan": "team", "event_units": 1, "amount_cents": 1},
            {"plan": "team", "event_units": 1, "retention_days": 90},
            {"plan": "custom", "event_units": 1, "retention_days": -1},
            {"plan": "custom", "event_units": 1, "retention_days": 7.5},
            {"plan": "custom", "event_units": 1, "retention_days": True},
            {"plan": "custom", "event_units": 1, "workspace_projects": True},
            {"plan": "custom", "event_units": 1, "delivery_capacity_per_second": None},
            {"plan": "enterprise", "event_units": 1},
        ):
            with self.subTest(data=data):
                self.assertEqual(self.post(data, kind="pricing-preview/").status_code, 400)

    def test_pricing_preview_over_envelope_never_extrapolates_checkout(self):
        for data in (
            {"plan": "free", "event_units": 50_001},
            {"plan": "flex", "event_units": 25_001},
            {"plan": "team", "event_units": 10_000_001},
            {"plan": "custom", "event_units": 1_000_000, "retention_days": 6},
            {"plan": "custom", "event_units": 1_000_000, "retention_days": 91},
            {"plan": "custom", "event_units": 1_000_000, "retention_days": 100},
            {"plan": "custom", "event_units": 1_000_000, "retention_days": 361},
            {"plan": "custom", "event_units": 1_000_000, "workspace_projects": 51},
            {
                "plan": "custom",
                "event_units": 1_000_000,
                "delivery_capacity_per_second": 225,
            },
        ):
            with self.subTest(data=data):
                reply = self.post(data, kind="pricing-preview/")
                self.assertEqual(reply.status_code, 422, reply.data)
                self.assertEqual(
                    reply.json(),
                    {
                        "code": "COMMERCIAL_REVIEW_REQUIRED",
                        "payment_available": False,
                        "commercial_review_required": True,
                    },
                )
        self.assertEqual(BillingRecord.objects.count(), 0)


configured = saml_fixture.configured


@pytest.mark.django_db
def test_bound_saml_token_is_not_global_even_for_same_owner_across_workspaces(configured):
    _, _, project, other, owner, *_ = configured
    binding = WorkspaceSAMLBinding.objects.get(membership=owner)
    token = _issue_scoped_token(binding, None)["token"]
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    quote = client.post(
        _path(project),
        {"resources": {"workspace_projects": 2}},
        format="json",
        secure=True,
    )
    assert quote.status_code == 200, quote.content
    assert client.get(_path(project, "commercial-entitlements/"), secure=True).status_code == 200
    assert client.get(_path(other, "commercial-entitlements/"), secure=True).status_code == 403
    inside = client.post(
        _path(project, "capacity-quotes/verify/"),
        {"quote": quote.json()["quote"]},
        format="json",
        secure=True,
    )
    assert inside.status_code == 200, inside.content
    outside = client.post(
        _path(other, "capacity-quotes/verify/"),
        {"quote": quote.json()["quote"]},
        format="json",
        secure=True,
    )
    assert outside.status_code == 403
    assert BillingRecord.objects.count() == 0


@pytest.mark.django_db
def test_pricing_preview_preserves_workspace_bound_saml_scope(configured):
    _, _, project, other, owner, *_ = configured
    binding = WorkspaceSAMLBinding.objects.get(membership=owner)
    token = _issue_scoped_token(binding, None)["token"]
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    quote = client.post(
        _path(project, "pricing-preview/"),
        {"plan": "custom", "event_units": 1_000_000},
        format="json",
        secure=True,
    )
    assert quote.status_code == 200, quote.content
    proof = {"quote": quote.json()["quote"]}
    assert client.post(
        _path(project, "pricing-preview/verify/"), proof, format="json", secure=True
    ).status_code == 200
    assert client.post(
        _path(other, "pricing-preview/verify/"), proof, format="json", secure=True
    ).status_code == 403
    assert BillingRecord.objects.count() == 0
