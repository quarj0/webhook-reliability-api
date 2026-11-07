"""Refund requests use recorded successful payments, never provider polling."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.controlplane.models import (
    AccountMembership, BillingRecord, BillingRefund, ControlToken,
    ProjectSubscription,
)
from apps.support.models import SupportEmailOutbox, SupportTicket
from apps.webhooks.models import Account, Project


@override_settings(
    SUPPORT_AI_API_KEY="test-key",
    SUPPORT_NOTIFICATION_EMAIL="",
)
class SupportRefundIntakeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="refund-owner@example.com", email="refund-owner@example.com",
        )
        self.account = Account.objects.create(name="Refund Team", slug="refund-team")
        self.project = Project.objects.create(
            account=self.account, name="Production", slug="production",
        )
        self.membership = AccountMembership.objects.create(
            user=self.user, account=self.account, role=AccountMembership.Role.OWNER,
        )
        self.subscription = ProjectSubscription.objects.create(
            project=self.project, provider=ProjectSubscription.Provider.DIRECT,
            plan_code="flex", status=ProjectSubscription.Status.ACTIVE,
        )
        _, token = ControlToken.issue(
            user=self.user, name="Refund tests",
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.headers = {"HTTP_AUTHORIZATION": "Bearer " + token}

    def payment(self, status=BillingRecord.Status.SUCCEEDED, *, reference="whr_refund_test"):
        return BillingRecord.objects.create(
            subscription=self.subscription, provider=BillingRecord.Provider.DIRECT,
            external_id=reference, plan_code="flex", amount_minor=3000,
            currency="GHS", status=status, occurred_at=timezone.now(),
            credits_granted=10000,
        )

    def request_refund(self, reference="whr_refund_test", *, reason="unused", project=None):
        return self.client.post(
            "/control/v1/support/tickets/",
            {
                "category": "refund", "subject": "Refund request for Flex",
                "description": "I have not used this purchase and want a refund.",
                "project_id": str(project.pk) if project else str(self.project.pk),
                "payment_reference": reference, "refund_reason": reason,
            },
            content_type="application/json", **self.headers,
        )

    @patch("apps.billing.views._paystack")
    def test_only_succeeded_payments_can_open_refund_tickets(self, provider):
        for state in ("pending", "failed", "abandoned", "refunded"):
            record = self.payment(state, reference="whr_" + state)
            with self.subTest(state=state):
                response = self.request_refund(record.external_id)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(SupportTicket.objects.count(), 0)
                self.assertEqual(SupportEmailOutbox.objects.count(), 0)
        provider.assert_not_called()

    @patch("apps.billing.views._paystack")
    def test_verified_success_creates_one_human_review_without_provider_call(self, provider):
        record = self.payment()
        response = self.request_refund()
        self.assertEqual(response.status_code, 201, response.content)
        ticket = SupportTicket.objects.get(category="refund")
        self.assertEqual(ticket.refund_billing_record, record)
        self.assertIn("Payment: confirmed successful", ticket.description)
        self.assertIn("purchase-specific", ticket.description)
        self.assertEqual(SupportEmailOutbox.objects.count(), 1)
        self.assertEqual(record.status, BillingRecord.Status.SUCCEEDED)
        repeated = self.request_refund()
        self.assertEqual(repeated.status_code, 409, repeated.content)
        self.assertEqual(repeated.json()["reference"], response.json()["reference"])
        self.assertEqual(SupportTicket.objects.count(), 1)
        self.assertEqual(SupportEmailOutbox.objects.count(), 1)
        provider.assert_not_called()

    def test_older_successful_payment_requires_human_review_not_auto_denial(self):
        record = self.payment()
        record.occurred_at = timezone.now() - timedelta(days=25)
        record.save(update_fields=["occurred_at"])
        result = self.request_refund(reason="incorrect")
        self.assertEqual(result.status_code, 201, result.content)
        self.assertIn("Checkout recorded over 14 days ago: yes",
                      SupportTicket.objects.get().description)

    def test_no_foreign_project_or_viewer_refund_requests(self):
        record = self.payment()
        outside_account = Account.objects.create(name="Other", slug="other-refund-team")
        outside_project = Project.objects.create(
            account=outside_account, name="Outside", slug="outside-refund",
        )
        result = self.request_refund(record.external_id, project=outside_project)
        self.assertEqual(result.status_code, 404)
        self.membership.role = AccountMembership.Role.VIEWER
        self.membership.save(update_fields=["role"])
        denied = self.request_refund(record.external_id)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(SupportTicket.objects.count(), 0)

    def test_payment_reference_from_another_project_is_not_accepted(self):
        other = Project.objects.create(
            account=self.account, name="Staging", slug="staging-refund",
        )
        other_subscription = ProjectSubscription.objects.create(
            project=other, provider=ProjectSubscription.Provider.DIRECT,
            plan_code="team", status=ProjectSubscription.Status.ACTIVE,
        )
        BillingRecord.objects.create(
            subscription=other_subscription,
            provider=BillingRecord.Provider.DIRECT,
            external_id="whr_foreign_charge", plan_code="team",
            amount_minor=9900, currency="GHS",
            status=BillingRecord.Status.SUCCEEDED, occurred_at=timezone.now(),
        )
        result = self.request_refund("whr_foreign_charge")
        self.assertEqual(result.status_code, 400)
        self.assertEqual(SupportTicket.objects.count(), 0)

    def test_no_duplicate_when_processor_refund_is_already_active(self):
        record = self.payment()
        BillingRefund.objects.create(
            billing_record=record, provider_refund_id="refund-123",
            amount_minor=3000, currency="GHS",
            status=BillingRefund.Status.PROCESSING,
        )
        result = self.request_refund()
        self.assertEqual(result.status_code, 400)
        self.assertEqual(SupportTicket.objects.count(), 0)

    def test_missing_project_reference_or_reason_does_not_create_ticket(self):
        self.payment()
        cases = (
            {"project_id": None},
            {"payment_reference": None},
            {"refund_reason": None},
        )
        for absent in cases:
            body = {
                "category": "refund", "subject": "Request a refund",
                "description": "I would like a refund for this unused charge.",
                "project_id": str(self.project.pk),
                "payment_reference": "whr_refund_test",
                "refund_reason": "unused",
            }
            for key in absent:
                body.pop(key)
            response = self.client.post(
                "/control/v1/support/tickets/", body,
                content_type="application/json", **self.headers,
            )
            self.assertEqual(response.status_code, 400, response.content)
            self.assertEqual(SupportTicket.objects.count(), 0)

    def test_billing_discrepancy_remains_available_for_unverified_debit(self):
        response = self.client.post(
            "/control/v1/support/tickets/",
            {"category": "billing", "subject": "Debited but checkout was pending",
             "description": "My bank shows a debit but the checkout did not complete.",
             "project_id": str(self.project.pk)},
            content_type="application/json", **self.headers,
        )
        self.assertEqual(response.status_code, 201, response.content)
        ticket = SupportTicket.objects.get()
        self.assertIsNone(ticket.refund_billing_record_id)

    @patch("apps.support.api.stream_answer")
    def test_refund_chat_explains_policy_without_polling_provider(self, model):
        response = self.client.post(
            "/control/v1/support/ai/",
            {"message": "Can I request a refund?", "project_id": str(self.project.pk)},
            content_type="application/json", **self.headers,
        )
        self.assertEqual(response.status_code, 200, response.content)
        body = b"".join(response.streaming_content).decode()
        self.assertIn("14 calendar days", body)
        self.assertIn('"kind": "refund_ticket"', body)
        self.assertEqual(SupportTicket.objects.count(), 0)
        model.assert_not_called()
