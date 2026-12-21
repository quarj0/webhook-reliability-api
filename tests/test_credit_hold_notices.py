from datetime import timedelta
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.billing.credit_hold_notices import dispatch_credit_hold_notices, notification_ready
from apps.billing.models import CreditHoldExpiryNotice
from apps.controlplane.models import AccountMembership, BillingRecord
from apps.webhooks.models import Account


@override_settings(
    RESEND_API_KEY="fixture-not-a-real-key", SUPPORT_EMAIL_FROM="support@example.test",
)
class CreditHoldNoticeTests(TestCase):
    def setUp(self):
        self.workspace = Account.objects.create(name="Fixture", slug="fixture")
        self.owner = get_user_model().objects.create_user(
            username="owner@example.test", email="owner@example.test",
        )
        self.membership = AccountMembership.objects.create(
            account=self.workspace, user=self.owner, role=AccountMembership.Role.OWNER,
        )
        self.notice = CreditHoldExpiryNotice.objects.create(
            workspace=self.workspace, target_id=uuid4(), bucket=timezone.now(),
            expired_units=3, expired_routed_items=7,
        )

    @patch("apps.billing.credit_hold_notices.httpx.post")
    def test_one_safe_notice_no_paid_feature_or_charge(self, post):
        post.return_value = Mock()
        self.assertFalse(notification_ready())
        self.assertEqual(dispatch_credit_hold_notices(), 1)
        self.assertTrue(notification_ready())
        self.assertEqual(dispatch_credit_hold_notices(), 0)
        self.assertEqual(post.call_count, 1)
        message = post.call_args.kwargs["json"]
        self.assertEqual(message["to"], ["owner@example.test"])
        self.assertIn("not delivered or charged", message["text"])
        self.assertIn("payloads were removed", message["text"])
        self.assertNotIn("fixture-not-a-real-key", str(message))
        self.assertEqual(BillingRecord.objects.count(), 0)
        self.notice.refresh_from_db()
        self.assertIsNotNone(self.notice.sent_at)

    @patch("apps.billing.credit_hold_notices.httpx.post")
    def test_retry_and_current_owner_scope(self, post):
        post.side_effect = httpx.ConnectError("fixture outage")
        self.assertEqual(dispatch_credit_hold_notices(), 0)
        self.notice.refresh_from_db()
        self.assertEqual(self.notice.attempts, 1)
        self.assertIsNone(self.notice.sent_at)
        self.membership.role = AccountMembership.Role.ADMIN
        self.membership.save(update_fields=["role"])
        successor = get_user_model().objects.create_user(
            username="successor@example.test", email="successor@example.test",
        )
        AccountMembership.objects.create(
            account=self.workspace, user=successor, role=AccountMembership.Role.OWNER,
        )
        self.notice.next_attempt_at = timezone.now() - timedelta(seconds=1)
        self.notice.save(update_fields=["next_attempt_at"])
        post.side_effect = None
        post.return_value = Mock()
        self.assertEqual(dispatch_credit_hold_notices(), 1)
        self.assertEqual(post.call_args.kwargs["json"]["to"], ["successor@example.test"])
        self.assertEqual(BillingRecord.objects.count(), 0)

    @patch("apps.billing.credit_hold_notices.httpx.post")
    def test_unverified_owner_and_closed_workspace_never_send(self, post):
        self.owner.email = "different@example.test"
        self.owner.save(update_fields=["email"])
        self.assertEqual(dispatch_credit_hold_notices(), 0)
        post.assert_not_called()
        self.workspace.is_active = False
        self.workspace.save(update_fields=["is_active"])
        self.notice.next_attempt_at = timezone.now() - timedelta(seconds=1)
        self.notice.save(update_fields=["next_attempt_at"])
        self.assertEqual(dispatch_credit_hold_notices(), 0)
        post.assert_not_called()
        self.notice.refresh_from_db()
        self.assertIsNotNone(self.notice.abandoned_at)

    @override_settings(RESEND_API_KEY="")
    @patch("apps.billing.credit_hold_notices.httpx.post")
    def test_unconfigured_mail_does_not_assert_readiness(self, post):
        self.assertEqual(dispatch_credit_hold_notices(), 0)
        self.assertFalse(notification_ready())
        post.assert_not_called()
