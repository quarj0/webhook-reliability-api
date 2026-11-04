"""Pricing, prepaid Flex credit accounting and production contact behavior."""

import hashlib
import hmac
import json
import time
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.controlplane.billing import _plan_catalog
from apps.controlplane.mfa import _totp
from apps.controlplane.models import BillingRecord, ProjectSubscription
from apps.controlplane.passwordless import verified_user
from apps.webhooks.models import Project
from apps.webhooks.usage import EventCreditsExhausted, consume_event_quota


class PricingAndMeteringTests(TestCase):
    def test_published_catalog_has_two_prepaid_paid_plans(self):
        with patch.dict("os.environ", {"BILLING_PLANS_JSON": ""}):
            plans = _plan_catalog()
        self.assertEqual(set(plans), {"team", "flex"})
        self.assertEqual(plans["team"]["amount_minor"], 9900)
        self.assertEqual(plans["team"]["monthly_event_quota"], 100000)
        self.assertEqual(plans["flex"]["amount_minor"], 3000)
        self.assertEqual(plans["flex"]["credits_per_purchase"], 10000)
        self.assertEqual(settings.HOOKSTRIDE_FREE_PLAN["monthly_event_quota"], 1000)

    @override_settings(PAYSTACK_SECRET_KEY="ps_test_webhook_secret")
    @patch("apps.controlplane.billing._paystack")
    def test_flex_topup_verifies_paystack_and_is_idempotent(self, paystack):
        verified_user(email="prepaid@example.com", workspace_name="Flex Test")
        project = Project.objects.get()
        record = BillingRecord.objects.create(
            subscription=project.subscription,
            provider="direct",
            external_id="whr_flex_purchase",
            plan_code="flex",
            amount_minor=3000,
            currency="GHS",
            status="pending",
            occurred_at=timezone.now(),
        )
        paystack.return_value = {
            "status": "success",
            "reference": record.external_id,
            "amount": 3000,
            "currency": "GHS",
        }
        body = json.dumps(
            {
                "event": "charge.success",
                "data": {"reference": record.external_id},
            }
        ).encode()
        sig = hmac.new(b"ps_test_webhook_secret", body, hashlib.sha512).hexdigest()
        with patch.dict("os.environ", {"BILLING_PLANS_JSON": ""}):
            for _ in range(2):
                response = self.client.post(
                    "/billing/webhooks/paystack/",
                    body,
                    content_type="application/json",
                    HTTP_X_PAYSTACK_SIGNATURE=sig,
                )
                self.assertEqual(response.status_code, 200)
        project.subscription.refresh_from_db()
        project.refresh_from_db()
        self.assertEqual(project.subscription.plan_code, "flex")
        self.assertEqual(project.subscription.metadata["flex_credits"], 10000)
        self.assertIsNone(project.monthly_event_quota)
        self.assertIsNone(project.subscription.current_period_end)
        self.assertEqual(BillingRecord.objects.get(pk=record.pk).status, "succeeded")

        consume_event_quota(project)
        project.subscription.refresh_from_db()
        self.assertEqual(project.subscription.metadata["flex_credits"], 9999)

    def test_flex_credits_are_consumed_and_stop_at_zero(self):
        verified_user(email="out-of-credit@example.com", workspace_name="Credit Test")
        project = Project.objects.get()
        subscription = project.subscription
        subscription.plan_code = "flex"
        subscription.metadata = {"flex_credits": 2}
        subscription.save(update_fields=["plan_code", "metadata"])
        project.monthly_event_quota = None
        project.save(update_fields=["monthly_event_quota"])
        consume_event_quota(project)
        consume_event_quota(project)
        with self.assertRaises(EventCreditsExhausted):
            consume_event_quota(project)
        subscription.refresh_from_db()
        self.assertEqual(subscription.metadata["flex_credits"], 0)
        self.assertEqual(project.usage_months.get().events_ingested, 2)

    def test_non_flex_uses_regular_monthly_quota(self):
        verified_user(email="free@example.com", workspace_name="Free Test")
        project = Project.objects.get()
        project.monthly_event_quota = 1
        project.save(update_fields=["monthly_event_quota"])
        consume_event_quota(project)
        from apps.webhooks.usage import EventQuotaExceeded

        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(project)

    def test_billing_page_shows_three_plans_and_verified_usage(self):
        user = verified_user(email="billing@example.com", workspace_name="Billing Test")
        project = Project.objects.get()
        self.client.force_login(user)
        started = self.client.post("/app/mfa/setup/start/", secure=True)
        code = _totp(started.json()["secret"], int(time.time()) // 30)
        self.client.post("/app/mfa/setup/confirm/", {"code": code}, secure=True)
        with patch.dict("os.environ", {"BILLING_PLANS_JSON": ""}):
            response = self.client.get(
                f"/app/projects/{project.pk}/billing/", secure=True
            )
        self.assertEqual(response.status_code, 200)
        for text in ("Free", "Team", "Flex", "GHS 99", "GHS 30", "100000"):
            self.assertContains(response, text)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    def test_billing_history_has_accessible_mobile_labels(self):
        from django.contrib.staticfiles import finders

        project = self._setup_paid_checkout_user()
        self._create_direct_charge(project)
        response = self.client.get(f"/app/projects/{project.pk}/billing/", secure=True)
        self.assertContains(response, 'class="workspace-table billing-history-table"')
        self.assertContains(response, 'data-label="Reference"')
        self.assertContains(response, 'data-label="Status"')
        self.assertContains(response, 'data-label="Action"')
        self.assertContains(response, "Verify with Paystack")
        self.assertContains(response, 'aria-controls="workspace-navigation"')
        self.assertIsNotNone(finders.find("dashboard/console.js"))
        self.assertIsNotNone(finders.find("dashboard/workspace-pages.css"))

    def _setup_paid_checkout_user(self):
        user = verified_user(email="checkout@example.com", workspace_name="Example")
        project = Project.objects.get()
        self.client.force_login(user)
        started = self.client.post("/app/mfa/setup/start/", secure=True)
        self.assertEqual(started.status_code, 200)
        code = _totp(started.json()["secret"], int(time.time()) // 30)
        confirmed = self.client.post(
            "/app/mfa/setup/confirm/", {"code": code}, secure=True
        )
        self.assertEqual(confirmed.status_code, 200)
        return project

    @override_settings(PAYSTACK_SECRET_KEY="")
    def test_unconfigured_paystack_disables_checkout_without_pending_charge(self):
        project = self._setup_paid_checkout_user()
        url = f"/app/projects/{project.pk}/billing/"
        page = self.client.get(url, secure=True)
        self.assertContains(page, "Checkout temporarily unavailable")
        self.assertNotContains(page, f'action="{url}checkout/"')
        response = self.client.post(
            url + "checkout/", {"plan_code": "team"}, secure=True
        )
        self.assertRedirects(response, url, fetch_redirect_response=False)
        self.assertEqual(BillingRecord.objects.count(), 0)
        self.assertContains(
            self.client.get(url, secure=True),
            "payment integration is not configured",
        )

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_fake")
    @patch("apps.controlplane.billing._paystack")
    def test_paystack_initialization_error_returns_to_billing(self, provider):
        project = self._setup_paid_checkout_user()
        provider.side_effect = ValueError("Payment provider unavailable.")
        url = f"/app/projects/{project.pk}/billing/"
        response = self.client.post(
            url + "checkout/", {"plan_code": "flex"}, secure=True
        )
        self.assertRedirects(response, url, fetch_redirect_response=False)
        self.assertEqual(
            BillingRecord.objects.get().status,
            BillingRecord.Status.FAILED,
        )
        self.assertContains(
            self.client.get(url, secure=True),
            "Paystack checkout. No paid plan was activated",
        )

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_fake")
    @patch("apps.controlplane.billing._paystack")
    def test_valid_paystack_checkout_redirects_to_trusted_provider(self, provider):
        project = self._setup_paid_checkout_user()
        provider.return_value = {
            "authorization_url": "https://checkout.paystack.com/mock-checkout"
        }
        response = self.client.post(
            f"/app/projects/{project.pk}/billing/checkout/",
            {"plan_code": "team"},
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response["Location"], "https://checkout.paystack.com/mock-checkout"
        )
        self.assertEqual(
            BillingRecord.objects.get().status,
            BillingRecord.Status.PENDING,
        )

    def _create_direct_charge(self, project, *, status="pending"):
        return BillingRecord.objects.create(
            subscription=project.subscription,
            provider=BillingRecord.Provider.DIRECT,
            external_id="whr_0123456789abcdef0123456789abcdef",
            plan_code="flex",
            amount_minor=3000,
            currency="GHS",
            status=status,
            occurred_at=timezone.now(),
        )

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    def test_production_and_staging_billing_remain_separate_for_same_account(self):
        production = self._setup_paid_checkout_user()
        staging = Project.objects.create(
            account=production.account,
            name="Staging",
            slug="staging",
            monthly_event_quota=None,
        )
        staging_subscription = ProjectSubscription.objects.create(
            project=staging,
            provider=ProjectSubscription.Provider.DIRECT,
            plan_code="flex",
            status=ProjectSubscription.Status.ACTIVE,
            metadata={"flex_credits": 10000},
        )
        production_record = self._create_direct_charge(production, status="failed")
        staging_reference = "whr_staging_success_001"
        BillingRecord.objects.create(
            subscription=staging_subscription,
            provider=BillingRecord.Provider.DIRECT,
            external_id=staging_reference,
            plan_code="flex",
            amount_minor=3000,
            currency="GHS",
            status=BillingRecord.Status.SUCCEEDED,
            occurred_at=timezone.now(),
        )

        staging_page = self.client.get(
            f"/app/projects/{staging.pk}/billing/", secure=True
        )
        self.assertContains(staging_page, "Billing for Staging")
        self.assertContains(staging_page, "Current plan: Flex")
        self.assertContains(staging_page, "10000 event credits remaining")
        self.assertContains(staging_page, staging_reference)
        self.assertNotContains(staging_page, production_record.external_id)
        self.assertContains(staging_page, 'aria-current="page"')
        self.assertEqual(
            self.client.session["console_selected_project_id"], str(staging.pk)
        )
        overview = self.client.get("/app/", secure=True)
        self.assertEqual(overview.context["project"].pk, staging.pk)

        production_page = self.client.get(
            f"/app/projects/{production.pk}/billing/", secure=True
        )
        self.assertContains(production_page, "Billing for Production")
        self.assertContains(production_page, "Current plan: Free")
        self.assertContains(production_page, production_record.external_id)
        self.assertNotContains(production_page, staging_reference)
        self.assertNotContains(production_page, "10000 event credits remaining")
        self.assertEqual(
            self.client.session["console_selected_project_id"], str(production.pk)
        )
        overview = self.client.get("/app/", secure=True)
        self.assertEqual(overview.context["project"].pk, production.pk)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_staging_purchase_cannot_be_verified_or_applied_from_production(
        self, paystack
    ):
        production = self._setup_paid_checkout_user()
        staging = Project.objects.create(
            account=production.account, name="Staging", slug="staging"
        )
        staging_subscription = ProjectSubscription.objects.create(
            project=staging,
            provider=ProjectSubscription.Provider.DIRECT,
            plan_code="free",
            status=ProjectSubscription.Status.ACTIVE,
        )
        staging_reference = "whr_staging_charge_001"
        staging_record = BillingRecord.objects.create(
            subscription=staging_subscription,
            provider=BillingRecord.Provider.DIRECT,
            external_id=staging_reference,
            plan_code="flex",
            amount_minor=3000,
            currency="GHS",
            status=BillingRecord.Status.PENDING,
            occurred_at=timezone.now(),
        )

        production_url = f"/app/projects/{production.pk}/billing/"
        staging_url = f"/app/projects/{staging.pk}/billing/"
        wrong_project = self.client.post(
            production_url + "verify/",
            {"reference": staging_reference},
            secure=True,
        )
        self.assertRedirects(
            wrong_project, production_url, fetch_redirect_response=False
        )
        paystack.assert_not_called()
        staging_record.refresh_from_db()
        self.assertEqual(staging_record.status, BillingRecord.Status.PENDING)
        production.subscription.refresh_from_db()
        self.assertEqual(production.subscription.plan_code, "free")
        self.assertEqual(production.subscription.metadata.get("flex_credits", 0), 0)

        paystack.return_value = {
            "status": "success",
            "reference": staging_reference,
            "amount": 3000,
            "currency": "GHS",
        }
        correct_project = self.client.post(
            staging_url + "verify/",
            {"reference": staging_reference},
            secure=True,
        )
        self.assertRedirects(
            correct_project, staging_url, fetch_redirect_response=False
        )
        self.assertEqual(paystack.call_count, 1)
        staging_record.refresh_from_db()
        staging_subscription.refresh_from_db()
        production.subscription.refresh_from_db()
        self.assertEqual(staging_record.status, BillingRecord.Status.SUCCEEDED)
        self.assertEqual(staging_subscription.plan_code, "flex")
        self.assertEqual(staging_subscription.metadata["flex_credits"], 10000)
        self.assertEqual(production.subscription.plan_code, "free")
        self.assertEqual(production.subscription.metadata.get("flex_credits", 0), 0)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_failed_local_checkout_can_reconcile_successful_payment(self, verify):
        project = self._setup_paid_checkout_user()
        record = self._create_direct_charge(project, status="failed")
        verify.return_value = {
            "status": "success",
            "reference": record.external_id,
            "amount": 3000,
            "currency": "GHS",
        }
        url = f"/app/projects/{project.pk}/billing/"
        response = self.client.get(url, secure=True)
        self.assertContains(response, "Verify with Paystack")
        response = self.client.post(
            url + "verify/", {"reference": record.external_id}, secure=True
        )
        self.assertRedirects(response, url, fetch_redirect_response=False)
        record.refresh_from_db()
        project.subscription.refresh_from_db()
        project.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.SUCCEEDED)
        self.assertEqual(project.subscription.plan_code, "flex")
        self.assertEqual(project.subscription.metadata["flex_credits"], 10000)
        self.assertIsNone(project.monthly_event_quota)
        self.assertEqual(verify.call_count, 1)

        response = self.client.post(
            url + "verify/", {"reference": record.external_id}, secure=True
        )
        self.assertRedirects(response, url, fetch_redirect_response=False)
        project.subscription.refresh_from_db()
        self.assertEqual(project.subscription.metadata["flex_credits"], 10000)
        self.assertEqual(verify.call_count, 1)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_paystack_callback_verifies_without_double_credit(self, verify):
        project = self._setup_paid_checkout_user()
        record = self._create_direct_charge(project)
        verify.return_value = {
            "status": "success",
            "reference": record.external_id,
            "amount": 3000,
            "currency": "GHS",
        }
        base_url = f"/app/projects/{project.pk}/billing/"
        response = self.client.get(
            base_url, {"reference": record.external_id}, secure=True
        )
        self.assertRedirects(response, base_url, fetch_redirect_response=False)
        signed_body = json.dumps(
            {"event": "charge.success", "data": {"reference": record.external_id}}
        ).encode()
        sig = hmac.new(b"sk_test_mock", signed_body, hashlib.sha512).hexdigest()
        webhook = self.client.post(
            "/billing/webhooks/paystack/",
            signed_body,
            content_type="application/json",
            HTTP_X_PAYSTACK_SIGNATURE=sig,
        )
        self.assertEqual(webhook.status_code, 200)
        record.refresh_from_db()
        project.subscription.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.SUCCEEDED)
        self.assertEqual(project.subscription.metadata["flex_credits"], 10000)
        self.assertEqual(verify.call_count, 1)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_mismatched_payment_cannot_activate_plan(self, verify):
        project = self._setup_paid_checkout_user()
        record = self._create_direct_charge(project)
        verify.return_value = {
            "status": "success",
            "reference": record.external_id,
            "amount": 2999,
            "currency": "GHS",
        }
        response = self.client.post(
            f"/app/projects/{project.pk}/billing/verify/",
            {"reference": record.external_id},
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        record.refresh_from_db()
        project.subscription.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.PENDING)
        self.assertEqual(project.subscription.plan_code, "free")
        self.assertEqual(project.subscription.metadata.get("flex_credits", 0), 0)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_manual_verification_cannot_access_another_workspaces_charge(self, verify):
        owner = verified_user(email="first@example.com", workspace_name="First")
        first = Project.objects.get(account__memberships__user=owner)
        verified_user(email="second@example.com", workspace_name="Second")
        second = Project.objects.exclude(pk=first.pk).first()
        record = self._create_direct_charge(second)
        self.client.force_login(owner)
        started = self.client.post("/app/mfa/setup/start/", secure=True)
        code = _totp(started.json()["secret"], int(time.time()) // 30)
        self.client.post("/app/mfa/setup/confirm/", {"code": code}, secure=True)
        response = self.client.post(
            f"/app/projects/{first.pk}/billing/verify/",
            {"reference": record.external_id},
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(verify.called)
        record.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.PENDING)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_paystack_webhook_provider_unavailable_retries(self, verify):
        verified_user(email="retry@example.com", workspace_name="Retry")
        project = Project.objects.get()
        record = self._create_direct_charge(project)
        body = json.dumps(
            {"event": "charge.success", "data": {"reference": record.external_id}}
        ).encode()
        sig = hmac.new(b"sk_test_mock", body, hashlib.sha512).hexdigest()
        verify.side_effect = ValueError("provider unavailable")
        response = self.client.post(
            "/billing/webhooks/paystack/",
            body,
            content_type="application/json",
            HTTP_X_PAYSTACK_SIGNATURE=sig,
        )
        self.assertEqual(response.status_code, 503)
        record.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.PENDING)
        verify.side_effect = None
        verify.return_value = {
            "status": "success",
            "reference": record.external_id,
            "amount": 3000,
            "currency": "GHS",
        }
        response = self.client.post(
            "/billing/webhooks/paystack/",
            body,
            content_type="application/json",
            HTTP_X_PAYSTACK_SIGNATURE=sig,
        )
        self.assertEqual(response.status_code, 200)
        project.subscription.refresh_from_db()
        self.assertEqual(project.subscription.metadata["flex_credits"], 10000)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_refunded_transaction_cannot_be_recredited(self, verify):
        project = self._setup_paid_checkout_user()
        record = self._create_direct_charge(project, status="refunded")
        response = self.client.post(
            f"/app/projects/{project.pk}/billing/verify/",
            {"reference": record.external_id},
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        project.subscription.refresh_from_db()
        record.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.REFUNDED)
        self.assertEqual(project.subscription.plan_code, "free")
        self.assertFalse(verify.called)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_abandoned_checkout_is_displayed_and_never_credits_plan(self, verify):
        project = self._setup_paid_checkout_user()
        record = self._create_direct_charge(project)
        verify.return_value = {
            "status": "abandoned",
            "reference": record.external_id,
            "amount": 3000,
            "currency": "GHS",
        }
        url = f"/app/projects/{project.pk}/billing/"
        response = self.client.post(
            url + "verify/", {"reference": record.external_id}, secure=True
        )
        self.assertRedirects(response, url, fetch_redirect_response=False)
        record.refresh_from_db()
        project.subscription.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.ABANDONED)
        self.assertEqual(project.subscription.plan_code, "free")
        self.assertEqual(project.subscription.metadata.get("flex_credits", 0), 0)
        self.assertEqual(verify.call_count, 1)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_abandoned_status_requires_matching_provider_details(self, verify):
        project = self._setup_paid_checkout_user()
        record = self._create_direct_charge(project)
        verify.return_value = {
            "status": "abandoned",
            "reference": record.external_id,
            "amount": 4000,
            "currency": "GHS",
        }
        url = f"/app/projects/{project.pk}/billing/"
        response = self.client.post(
            url + "verify/", {"reference": record.external_id}, secure=True
        )
        self.assertRedirects(response, url, fetch_redirect_response=False)
        record.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.PENDING)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_failed_status_is_recorded_without_crediting_plan(self, verify):
        project = self._setup_paid_checkout_user()
        record = self._create_direct_charge(project)
        verify.return_value = {
            "status": "failed",
            "reference": record.external_id,
            "amount": 3000,
            "currency": "GHS",
        }
        response = self.client.post(
            f"/app/projects/{project.pk}/billing/verify/",
            {"reference": record.external_id},
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        record.refresh_from_db()
        project.subscription.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.FAILED)
        self.assertEqual(project.subscription.plan_code, "free")

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_api_billing_overview_refreshes_abandoned_checkout(self, verify):
        from rest_framework.test import APIRequestFactory, force_authenticate

        from apps.billing.control_api import BillingOverviewView

        project = self._setup_paid_checkout_user()
        record = self._create_direct_charge(project)
        verify.return_value = {
            "status": "abandoned",
            "reference": record.external_id,
            "amount": 3000,
            "currency": "GHS",
        }
        request = APIRequestFactory().get(
            f"/control/v1/projects/{project.pk}/billing/"
        )
        user = project.account.memberships.get(is_active=True).user
        force_authenticate(request, user=user)
        response = BillingOverviewView.as_view()(request, project_id=project.pk)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["records"][0]["status"], "abandoned")
        self.assertEqual(verify.call_count, 1)
        record.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.ABANDONED)
        project.subscription.refresh_from_db()
        self.assertEqual(project.subscription.plan_code, "free")

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_pending_overview_recheck_is_not_blocked_by_stale_lock(self, verify):
        from rest_framework.test import APIRequestFactory, force_authenticate

        from apps.billing.control_api import BillingOverviewView

        project = self._setup_paid_checkout_user()
        record = self._create_direct_charge(project)
        verify.side_effect = [
            {
                "status": "pending",
                "reference": record.external_id,
                "amount": 3000,
                "currency": "GHS",
            },
            {
                "status": "abandoned",
                "reference": record.external_id,
                "amount": 3000,
                "currency": "GHS",
            },
        ]
        user = project.account.memberships.get(is_active=True).user
        path = f"/control/v1/projects/{project.pk}/billing/"
        cache_key = f"hookstride:billing:verify:{record.pk}"
        cache.delete(cache_key)
        for expected in ("pending", "abandoned"):
            request = APIRequestFactory().get(path)
            force_authenticate(request, user=user)
            response = BillingOverviewView.as_view()(request, project_id=project.pk)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data["records"][0]["status"], expected)
            self.assertIsNone(cache.get(cache_key))
        self.assertEqual(verify.call_count, 2)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_mock")
    @patch("apps.controlplane.billing._paystack")
    def test_unpaid_transaction_remains_pending_on_callback(self, verify):
        project = self._setup_paid_checkout_user()
        record = self._create_direct_charge(project)
        verify.return_value = {
            "status": "pending",
            "reference": record.external_id,
            "amount": 3000,
            "currency": "GHS",
        }
        url = f"/app/projects/{project.pk}/billing/"
        response = self.client.get(url, {"reference": record.external_id}, secure=True)
        self.assertRedirects(response, url, fetch_redirect_response=False)
        project.subscription.refresh_from_db()
        record.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.PENDING)
        self.assertEqual(project.subscription.plan_code, "free")
        self.assertEqual(project.subscription.metadata.get("flex_credits", 0), 0)

    def test_disabled_flex_subscription_cannot_send_unlimited_events(self):
        verified_user(email="suspended@example.com", workspace_name="Suspended")
        project = Project.objects.get()
        project.monthly_event_quota = None
        project.save(update_fields=["monthly_event_quota"])
        subscription = project.subscription
        subscription.plan_code = "flex"
        subscription.status = ProjectSubscription.Status.CANCELLED
        subscription.metadata = {"flex_credits": 100}
        subscription.save(update_fields=["plan_code", "status", "metadata"])
        with self.assertRaises(EventCreditsExhausted):
            consume_event_quota(project)

    def test_expired_team_uses_free_quota_even_before_scheduler(self):
        verified_user(email="expired@example.com", workspace_name="Expired")
        project = Project.objects.get()
        project.monthly_event_quota = 100000
        project.save(update_fields=["monthly_event_quota"])
        subscription = project.subscription
        subscription.plan_code = "team"
        subscription.current_period_end = timezone.now() - timezone.timedelta(days=1)
        subscription.save(update_fields=["plan_code", "current_period_end"])
        # The quota is capped at Free even if periodic expiration has not run.
        from apps.webhooks.models import UsageMonthly
        from apps.webhooks.usage import EventQuotaExceeded, current_period_start

        UsageMonthly.objects.create(
            project=project,
            period_start=current_period_start(),
            events_ingested=settings.CONTROL_DEFAULT_EVENT_QUOTA,
        )
        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(project)


class PublicContactTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    @override_settings(
        RESEND_API_KEY="re_test", AUTH_EMAIL_FROM="Hookstride <noreply@example.com>"
    )
    @patch.dict("os.environ", {"HOOKSTRIDE_SUPPORT_EMAIL": "support@example.com"})
    def test_contact_get_renders_real_form_and_docs_link(self):
        response = self.client.get("/contact/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="message"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, "Explore API docs")
        self.assertNotContains(response, "Questions or privacy requests?")

    @override_settings(
        RESEND_API_KEY="re_test", AUTH_EMAIL_FROM="Hookstride <noreply@example.com>"
    )
    @patch("config.public_pages._mail")
    @patch.dict("os.environ", {"HOOKSTRIDE_SUPPORT_EMAIL": "support@example.com"})
    def test_public_contact_form_sends_to_configured_mailbox(self, mail):
        response = self.client.post(
            "/contact/",
            {
                "name": "Example",
                "email": "example@company.com",
                "topic": "integration",
                "message": "Please help with a webhook delivery status.",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Your message has been submitted")
        mail.assert_called_once()
        args = mail.call_args.args
        self.assertEqual(args[0], "support@example.com")
        self.assertIn("example@company.com", args[2])

    @override_settings(
        RESEND_API_KEY="re_test", AUTH_EMAIL_FROM="Hookstride <noreply@example.com>"
    )
    @patch("config.public_pages._mail")
    @patch.dict("os.environ", {"HOOKSTRIDE_SUPPORT_EMAIL": "support@example.com"})
    def test_contact_is_throttled_without_leaking_message(self, mail):
        data = {
            "name": "Example",
            "email": "example@company.com",
            "topic": "security",
            "message": "Security enquiry concerning webhook deliveries.",
        }
        self.client.post("/contact/", data)
        result = self.client.post("/contact/", data)
        self.assertContains(result, "wait a minute")
        mail.assert_called_once()

    @override_settings(
        RESEND_API_KEY="re_test", AUTH_EMAIL_FROM="Hookstride <noreply@example.com>"
    )
    @patch("config.public_pages._mail")
    @patch.dict("os.environ", {"HOOKSTRIDE_SUPPORT_EMAIL": "support@example.com"})
    def test_contact_honeypot_ignores_bot_submissions(self, mail):
        response = self.client.post(
            "/contact/",
            {
                "name": "Bot",
                "email": "bot@example.com",
                "topic": "other",
                "message": "Some content for hidden form field submission.",
                "website": "https://spam.example",
            },
        )
        self.assertEqual(response.status_code, 200)
        mail.assert_not_called()
