from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import httpx
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.billing.credit_hold_notices import (
    _provider_identity,
    _record_tick,
    dispatch_credit_hold_notices,
    notification_ready,
    observe_alert_delivery,
    worker_evidence_ready,
)
from apps.billing.models import CreditHoldExpiryNotice
from apps.controlplane.models import AccountMembership, BillingRecord
from apps.webhooks.models import Account


def accepted_response():
    request = httpx.Request("POST", "https://api.resend.com/emails")
    return httpx.Response(200, json={"id": str(uuid4())}, request=request)


@override_settings(
    RESEND_API_KEY="fixture-not-a-real-key",
    SUPPORT_EMAIL_FROM="support@example.test",
)
class CreditHoldNoticeTests(TestCase):
    def setUp(self):
        self.workspace = Account.objects.create(name="Fixture", slug="fixture")
        self.owner = get_user_model().objects.create_user(
            username="owner@example.test",
            email="owner@example.test",
        )
        self.membership = AccountMembership.objects.create(
            account=self.workspace,
            user=self.owner,
            role=AccountMembership.Role.OWNER,
        )
        self.notice = CreditHoldExpiryNotice.objects.create(
            workspace=self.workspace,
            target_id=uuid4(),
            bucket=timezone.now(),
            expired_units=3,
            expired_routed_items=7,
        )

    @patch("apps.alerts.tasks._safe_message", return_value={})
    @patch("apps.alerts.tasks.httpx.post")
    def test_existing_alert_can_restore_provider_evidence_without_a_probe(self, post, message):
        from types import SimpleNamespace

        from apps.alerts.tasks import _send_email

        _record_tick(timezone.now(), identity=_provider_identity())
        self.assertFalse(worker_evidence_ready())
        alert = SimpleNamespace(id=uuid4(), attempts=1)
        post.return_value = accepted_response()
        _send_email(alert)
        self.assertTrue(worker_evidence_ready())
        post.side_effect = httpx.ConnectError("fixture")
        with self.assertRaises(httpx.ConnectError):
            _send_email(SimpleNamespace(id=uuid4(), attempts=1))
        self.assertFalse(worker_evidence_ready())
        post.side_effect = None
        alert.attempts = 2
        _send_email(alert)
        self.assertFalse(worker_evidence_ready())
        self.assertEqual(post.call_count, 3)

    def test_alert_receipt_does_not_impersonate_worker_or_override_newer_failure(self):
        now = timezone.now()
        identity = _provider_identity()
        observe_alert_delivery(now, response=accepted_response())
        self.assertFalse(worker_evidence_ready(now))
        _record_tick(now, identity=identity)
        with self.settings(RESEND_API_KEY="", SECRET_KEY="independent-sync"):
            self.assertTrue(worker_evidence_ready(now))
            self.assertFalse(notification_ready(now))
        observe_alert_delivery(now, error=httpx.ConnectError("fixture"))
        self.assertFalse(worker_evidence_ready(now))
        _record_tick(now + timedelta(seconds=1), identity=identity)
        self.assertFalse(worker_evidence_ready(now))
        observe_alert_delivery(now + timedelta(seconds=2), response=accepted_response())
        self.assertTrue(worker_evidence_ready(now + timedelta(seconds=3)))
        self.assertFalse(worker_evidence_ready(now + timedelta(minutes=4)))
        with self.settings(SUPPORT_EMAIL_FROM="new@example.test"):
            _record_tick(now + timedelta(seconds=4), identity=_provider_identity())
            self.assertFalse(worker_evidence_ready(now + timedelta(seconds=5)))

    @patch("apps.billing.credit_hold_notices.httpx.post")
    def test_one_safe_notice_no_paid_feature_or_charge(self, post):
        post.return_value = accepted_response()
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
            username="successor@example.test",
            email="successor@example.test",
        )
        AccountMembership.objects.create(
            account=self.workspace,
            user=successor,
            role=AccountMembership.Role.OWNER,
        )
        self.notice.next_attempt_at = timezone.now() - timedelta(seconds=1)
        self.notice.save(update_fields=["next_attempt_at"])
        post.side_effect = None
        post.return_value = accepted_response()
        self.assertEqual(dispatch_credit_hold_notices(), 1)
        self.assertEqual(post.call_args.kwargs["json"]["to"], ["successor@example.test"])
        self.assertEqual(BillingRecord.objects.count(), 0)

    @patch("apps.billing.credit_hold_notices.httpx.post")
    def test_provider_outage_stays_unready_on_idle_tick_recovers_on_real_receipt(self, post):
        now = timezone.now()
        _record_tick(now, identity=_provider_identity())
        self.assertFalse(notification_ready())
        self.notice.next_attempt_at = now
        self.notice.save(update_fields=["next_attempt_at"])
        other = CreditHoldExpiryNotice.objects.create(
            workspace=self.workspace,
            target_id=uuid4(),
            bucket=now + timedelta(seconds=1),
            next_attempt_at=now + timedelta(seconds=1),
            expired_units=1,
            expired_routed_items=1,
        )
        post.side_effect = httpx.ConnectError("fixture outage")
        with patch(
            "apps.billing.credit_hold_notices.timezone.now", return_value=now + timedelta(seconds=2)
        ):
            self.assertEqual(dispatch_credit_hold_notices(), 0)
            self.assertFalse(notification_ready())
            other.refresh_from_db()
            self.assertEqual(other.attempts, 0)
        other.next_attempt_at = now + timedelta(minutes=5)
        other.save(update_fields=["next_attempt_at"])
        post.reset_mock()
        with patch(
            "apps.billing.credit_hold_notices.timezone.now",
            return_value=now + timedelta(seconds=60),
        ):
            self.assertEqual(dispatch_credit_hold_notices(), 0)
            self.assertFalse(notification_ready())
        post.assert_not_called()
        self.notice.next_attempt_at = now + timedelta(minutes=1)
        self.notice.save(update_fields=["next_attempt_at"])
        post.side_effect = None
        post.return_value = accepted_response()
        with patch(
            "apps.billing.credit_hold_notices.timezone.now",
            return_value=now + timedelta(seconds=121),
        ):
            self.assertEqual(dispatch_credit_hold_notices(), 1)
            self.assertTrue(notification_ready())

    @patch("apps.billing.credit_hold_notices.httpx.post")
    def test_bad_recipient_does_not_mark_a_service_wide_outage(self, post):
        request = httpx.Request("POST", "https://api.resend.com/emails")
        post.return_value = httpx.Response(422, request=request)
        now = timezone.now()
        _record_tick(now, identity=_provider_identity(), provider_outage=False)
        self.assertEqual(dispatch_credit_hold_notices(), 0)
        self.assertTrue(notification_ready())
        self.notice.refresh_from_db()
        self.assertIsNone(self.notice.sent_at)

    def test_out_of_order_reports_cannot_clear_failure_or_revoke_recovery(self):
        now = timezone.now()
        identity = _provider_identity()
        _record_tick(now, identity=identity, provider_outage=True)
        _record_tick(now - timedelta(seconds=1), identity=identity, provider_outage=False)
        _record_tick(now, identity=identity, provider_outage=False)
        self.assertFalse(notification_ready())
        _record_tick(now + timedelta(seconds=1), identity=identity, provider_outage=False)
        _record_tick(now - timedelta(seconds=2), identity=identity, provider_outage=True)
        self.assertFalse(notification_ready(now))
        self.assertTrue(notification_ready(now + timedelta(seconds=1)))
        self.assertFalse(notification_ready(now + timedelta(minutes=4)))

    @patch("apps.billing.credit_hold_notices.httpx.post")
    def test_success_status_without_trackable_receipt_never_asserts_readiness(self, post):
        request = httpx.Request("POST", "https://api.resend.com/emails")
        post.return_value = httpx.Response(200, json={"id": "not-valid"}, request=request)
        self.assertEqual(dispatch_credit_hold_notices(), 0)
        self.assertFalse(notification_ready())
        self.notice.refresh_from_db()
        self.assertIsNone(self.notice.sent_at)

    def test_provider_evidence_mac_is_bound_to_signing_secret(self):
        now = timezone.now()
        identity = _provider_identity()
        self.assertEqual(len(identity), 64)
        self.assertNotIn("fixture-not-a-real-key", identity)
        _record_tick(now, identity=identity, provider_outage=False)
        self.assertTrue(notification_ready(now))
        with override_settings(SECRET_KEY="fixture-rotated-signing-secret"):
            self.assertNotEqual(_provider_identity(), identity)
            self.assertFalse(notification_ready(now))
        self.assertEqual(_provider_identity(), identity)

    @patch("apps.billing.credit_hold_notices.httpx.post")
    def test_stale_proof_or_changed_sender_or_credentials_cannot_open_fence(self, post):
        now = timezone.now()
        identity = _provider_identity()
        _record_tick(now, identity=identity, provider_outage=False)
        self.assertTrue(notification_ready())
        with self.settings(SUPPORT_EMAIL_FROM="different@example.test"):
            self.assertFalse(notification_ready())
        with self.settings(RESEND_API_KEY="different-fixture-key"):
            self.assertFalse(notification_ready())
            _record_tick(now, identity=identity, provider_outage=False)
            self.assertFalse(notification_ready())
        tomorrow = now + timedelta(hours=25)
        _record_tick(tomorrow, identity=identity)
        self.assertFalse(notification_ready(tomorrow))
        post.assert_not_called()

    @patch("apps.billing.credit_hold_notices.httpx.post")
    def test_suspended_old_retry_cannot_exceed_provider_idempotency_window(self, post):
        now = timezone.now()
        self.notice.attempts = 1
        self.notice.first_attempt_at = now - timedelta(hours=25)
        self.notice.next_attempt_at = now
        self.notice.save(update_fields=["attempts", "first_attempt_at", "next_attempt_at"])
        self.assertEqual(dispatch_credit_hold_notices(), 0)
        self.notice.refresh_from_db()
        self.assertIsNotNone(self.notice.abandoned_at)
        self.assertIsNone(self.notice.sent_at)
        post.assert_not_called()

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
