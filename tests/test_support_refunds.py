"""Refund support must follow the published policy without external payment calls."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    BillingRefund,
    ControlToken,
    ProjectSubscription,
    UserMFA,
)
from apps.support.models import SupportTicket
from apps.webhooks.models import Account, Endpoint, Event, Project


class RefundTicketTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="refund-member@example.com")
        self.account = Account.objects.create(name="Billing Team", slug="refund-team")
        self.project = Project.objects.create(account=self.account, name="Billed", slug="billed")
        self.membership = AccountMembership.objects.create(
            account=self.account, user=self.user, role=AccountMembership.Role.OWNER,
        )
        UserMFA.objects.create(
            user=self.user, encrypted_secret="test-only", confirmed_at=timezone.now(),
        )
        _, token = ControlToken.issue(
            user=self.user, name="Test", expires_at=timezone.now() + timedelta(hours=2),
            mfa_verified=True,
        )
        self.auth = {"HTTP_AUTHORIZATION": "Bearer " + token}
        self.subscription = ProjectSubscription.objects.create(
            project=self.project, provider=ProjectSubscription.Provider.DIRECT,
            plan_code="team", status=ProjectSubscription.Status.ACTIVE,
        )
        self.payment = BillingRecord.objects.create(
            subscription=self.subscription, provider=BillingRecord.Provider.DIRECT,
            external_id="whr_refund_test_001", plan_code="team", amount_minor=3000,
            currency="GHS", status=BillingRecord.Status.SUCCEEDED,
            occurred_at=timezone.now() - timedelta(days=2),
        )

    def send(self, **values):
        body = {
            "category": "refund", "project_id": str(self.project.pk),
            "payment_reference": self.payment.external_id,
            "refund_reason": "unused_purchase",
            "subject": "Please review this prepaid payment",
            "description": "I did not use the prepaid entitlement.",
            **values,
        }
        return self.client.post(
            "/control/v1/support/tickets/", body,
            content_type="application/json", **self.auth,
        )

    @patch("apps.billing.views._paystack")
    @patch("apps.support.api.enqueue_notifications")
    def test_verified_successful_payment_creates_linked_ticket_without_api_calls(
        self, notify, paystack,
    ):
        reply = self.send()
        self.assertEqual(reply.status_code, 201, reply.content)
        self.assertEqual(SupportTicket.objects.count(), 1)
        ticket = SupportTicket.objects.get()
        self.assertEqual(ticket.payment_record_id, self.payment.pk)
        self.assertEqual(ticket.refund_reason, "unused_purchase")
        self.assertFalse(ticket.refund_requires_review)
        self.assertFalse(reply.json()["requires_review"])
        paystack.assert_not_called()
        notify.assert_not_called()

    @patch("apps.billing.views._paystack")
    def test_unconfirmed_payment_states_never_create_refund_ticket(self, paystack):
        for status in (
            BillingRecord.Status.PENDING,
            BillingRecord.Status.FAILED,
            BillingRecord.Status.ABANDONED,
            BillingRecord.Status.REFUNDED,
        ):
            with self.subTest(status=status):
                self.payment.status = status
                self.payment.save(update_fields=["status"])
                reply = self.send()
                self.assertEqual(reply.status_code, 400, reply.content)
                self.assertEqual(SupportTicket.objects.count(), 0)
        paystack.assert_not_called()

    @patch("apps.billing.views._paystack")
    def test_foreign_or_unknown_payment_reference_creates_no_ticket(self, paystack):
        outside = Account.objects.create(name="Outside", slug="outside-refund")
        project = Project.objects.create(account=outside, name="Other", slug="other-refund")
        subscription = ProjectSubscription.objects.create(
            project=project, provider=ProjectSubscription.Provider.DIRECT, plan_code="team",
        )
        other = BillingRecord.objects.create(
            subscription=subscription, provider=BillingRecord.Provider.DIRECT,
            external_id="whr_someone_else", amount_minor=3000, currency="GHS",
            plan_code="team", status=BillingRecord.Status.SUCCEEDED,
            occurred_at=timezone.now(),
        )
        for reference in ("does-not-exist", other.external_id):
            with self.subTest(reference=reference):
                reply = self.send(payment_reference=reference)
                self.assertEqual(reply.status_code, 400, reply.content)
                self.assertEqual(SupportTicket.objects.count(), 0)
        paystack.assert_not_called()

    def test_refund_requires_owner_of_billed_project(self):
        self.membership.role = AccountMembership.Role.DEVELOPER
        self.membership.save(update_fields=["role"])
        reply = self.send()
        self.assertEqual(reply.status_code, 403)
        self.assertEqual(SupportTicket.objects.count(), 0)

    def test_refund_requires_billed_project_reference_and_reason(self):
        for changes in (
            {"project_id": None},
            {"payment_reference": ""},
            {"refund_reason": ""},
        ):
            with self.subTest(changes=changes):
                reply = self.send(**changes)
                self.assertEqual(reply.status_code, 400)
                self.assertEqual(SupportTicket.objects.count(), 0)

    def test_duplicate_open_refund_tickets_are_not_created(self):
        first = self.send()
        self.assertEqual(first.status_code, 201, first.content)
        second = self.send()
        self.assertEqual(second.status_code, 400, second.content)
        self.assertEqual(SupportTicket.objects.count(), 1)

    def test_already_processed_refund_blocks_repeated_request(self):
        BillingRefund.objects.create(
            billing_record=self.payment,
            provider_refund_id="paystack-refund-test-1",
            amount_minor=3000, currency="GHS",
            status=BillingRefund.Status.PROCESSED,
        )
        reply = self.send()
        self.assertEqual(reply.status_code, 400, reply.content)
        self.assertEqual(SupportTicket.objects.count(), 0)

    def test_partial_use_and_older_purchase_get_manual_review_not_promise(self):
        endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.org/events",
        )
        Event.objects.create(
            endpoint=endpoint, event_type="task.created", payload={"value": 1},
            created_at=timezone.now(),
        )
        partial = self.send()
        self.assertEqual(partial.status_code, 201, partial.content)
        self.assertTrue(partial.json()["requires_review"])
        self.assertTrue(SupportTicket.objects.get().refund_requires_review)
        SupportTicket.objects.all().delete()

        self.payment.occurred_at = timezone.now() - timedelta(days=16)
        self.payment.save(update_fields=["occurred_at"])
        late = self.send()
        self.assertEqual(late.status_code, 201, late.content)
        self.assertTrue(late.json()["requires_review"])

    def test_exceptional_charge_reason_always_gets_individual_review(self):
        reply = self.send(refund_reason="duplicate_charge")
        self.assertEqual(reply.status_code, 201, reply.content)
        self.assertTrue(reply.json()["requires_review"])

    def test_non_refund_ticket_does_not_trigger_payment_queries(self):
        reply = self.send(
            category="billing", refund_reason="", payment_reference="",
        )
        self.assertEqual(reply.status_code, 400)
        self.assertEqual(SupportTicket.objects.count(), 0)
        reply = self.send(
            category="billing",
            refund_reason=None,
            payment_reference=None,
        )
        self.assertEqual(reply.status_code, 400)
        self.assertEqual(SupportTicket.objects.count(), 0)

    @override_settings(SUPPORT_AI_API_KEY="test-key")
    @patch("apps.support.api.stream_answer")
    def test_refund_chat_opens_relevant_form_without_ticket_or_provider_call(self, model):
        reply = self.client.post(
            "/control/v1/support/ai/",
            {"message": "Can I request a refund for my payment?",
             "project_id": str(self.project.pk)},
            content_type="application/json", **self.auth,
        )
        self.assertEqual(reply.status_code, 200)
        body = b"".join(reply.streaming_content).decode()
        self.assertIn('"kind": "refund_ticket"', body)
        self.assertIn("14 calendar days", body)
        self.assertEqual(SupportTicket.objects.count(), 0)
        model.assert_not_called()
