"""Security and deduplication tests for opt-in terminal failure notifications."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.alerts.models import FailureAlertOutbox, FailureAlertPreference, FailureAlertRateWindow
from apps.alerts.policy import locked_window, workspace_budget_snapshot
from apps.alerts.tasks import (
    MAX_PER_PROJECT_HOUR,
    _safe_message,
    deliver_failure_alerts,
    owner_is_verified,
    queue_failure,
    reconcile_failure_alerts,
)
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.webhooks.models import Account, Endpoint, Event, Project


class FailureAlertTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_user(
            username="alerts-owner@example.net", email="alerts-owner@example.net"
        )
        self.viewer = User.objects.create_user(
            username="alerts-viewer@example.net", email="alerts-viewer@example.net"
        )
        self.other = User.objects.create_user(
            username="other-owner@example.net", email="other-owner@example.net"
        )
        self.account = Account.objects.create(name="Alerts", slug="alerts-tenant")
        other_account = Account.objects.create(name="Other", slug="alerts-foreign")
        self.project = Project.objects.create(
            account=self.account, name="Staging", slug="staging"
        )
        self.foreign = Project.objects.create(
            account=other_account, name="Other", slug="other"
        )
        AccountMembership.objects.create(
            account=self.account, user=self.owner, role=AccountMembership.Role.OWNER
        )
        AccountMembership.objects.create(
            account=self.account, user=self.viewer, role=AccountMembership.Role.VIEWER
        )
        AccountMembership.objects.create(
            account=other_account, user=self.other, role=AccountMembership.Role.OWNER
        )
        for user in (self.owner, self.other):
            UserMFA.objects.create(
                user=user, encrypted_secret="test-only", confirmed_at=timezone.now()
            )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="test-only",
            url="https://receiver.example.net/hook",
        )
        self.preference = FailureAlertPreference.objects.create(
            project=self.project, owner=self.owner, enabled=False
        )
        self.client = APIClient()
        self.authenticate(self.owner)

    def authenticate(self, user):
        _, raw = ControlToken.issue(
            user=user, name="Tests",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=user in (self.owner, self.other),
        )
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)

    def paid_plan(self, plan="team"):
        return ProjectSubscription.objects.update_or_create(
            project=self.project, defaults={"provider": "direct", "plan_code": plan},
        )[0]

    def url(self, project=None):
        return f"/control/v1/projects/{project or self.project.pk}/alerts/"

    def failed_event(self, *, state=Event.Status.FAILED, suffix=""):
        return Event.objects.create(
            endpoint=self.endpoint, event_type="test.failed" + suffix,
            payload={"credit_card": "NOT_A_REAL_CARD", "secret": "DO_NOT_EMAIL"},
            status=state,
        )

    @override_settings(
        HOOKSTRIDE_SLACK_ALERT_PLANS=("team",),
        HOOKSTRIDE_WEBHOOK_ALERT_PLANS=("team",),
        WEBHOOK_EGRESS_PROXY="http://proxy:3128",
        WEBHOOK_INGRESS_ENCRYPTION_KEY="a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=",
    )
    def test_external_channel_is_write_only_revision_bound_and_scoped(self):
        from apps.alerts.channels import active_channel
        from apps.alerts.models import ProjectNotificationChannel

        self.paid_plan()
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        url = self.url() + "channel/"
        target = "https://hooks.slack.com/services/T123/B456/Secret123"
        with patch("apps.alerts.channels.validate_public_webhook_url"):
            created = self.client.put(url, {"kind": "slack", "url": target}, format="json")
        self.assertEqual(created.status_code, 200, created.data)
        self.assertEqual(created.data["selected"], "slack")
        self.assertNotIn(target, str(created.data))
        config = ProjectNotificationChannel.objects.get(project=self.project)
        self.assertNotIn("Secret123", config.ciphertext)
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        queue_failure(self.failed_event().pk)
        outbox = FailureAlertOutbox.objects.get(project=self.project)
        self.assertEqual(outbox.channel_revision, config.revision)
        self.assertEqual(outbox.channel_kind, "slack")
        self.assertTrue(active_channel(outbox))
        self.assertEqual(FailureAlertRateWindow.objects.get(project=self.project).reserved_count, 1)
        with patch("apps.alerts.channels.validate_public_webhook_url"):
            replaced = self.client.put(url, {"kind": "webhook", "url": "https://example.net/alerts",
                "secret": "s" * 32}, format="json")
        self.assertEqual(replaced.status_code, 200, replaced.data)
        self.assertFalse(active_channel(outbox))
        with (
            patch("apps.alerts.tasks.send_external") as send,
            patch("apps.alerts.tasks._send_email") as email,
        ):
            deliver_failure_alerts()
            send.assert_not_called()
            email.assert_not_called()
        outbox.refresh_from_db()
        self.assertEqual(outbox.status, "suppressed")
        self.assertEqual(self.client.get(self.url(self.foreign.pk) + "channel/").status_code, 404)
        self.authenticate(self.viewer)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.put(url, {"kind": "email"}, format="json").status_code, 403)
        self.authenticate(self.owner)
        self.assertEqual(
            self.client.put(url, {"kind": "email"}, format="json").data["selected"], "email",
        )

    @override_settings(
        HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False,
        HOOKSTRIDE_SLACK_ALERT_PLANS=("free",),
        HOOKSTRIDE_WEBHOOK_ALERT_PLANS=("free",),
        HOOKSTRIDE_WORKSPACE_ALERTS_PER_HOUR=None,
        HOOKSTRIDE_WORKSPACE_ALERTS_PER_MONTH=9,
        HOOKSTRIDE_PAID_ALERTS_PER_PROJECT_HOUR=5,
        HOOKSTRIDE_PAID_ALERTS_PER_WORKSPACE_HOUR=5,
        GO_RECOVERY_ALERTS_ENABLED=True,
    )
    def test_free_is_email_only_with_a_fixed_shared_utc_hour(self):
        from apps.alerts.models import ProjectAlertPolicy, RecoveryAlertPreference

        initial = self.client.get(self.url()).data
        self.assertEqual(initial["alert_entitlements"], {
            "tier": "free", "max_alerts_per_hour": 1,
            "recovery": False, "recovery_available": False,
            "channels": ["email"], "settings_enabled": False,
        })
        self.assertFalse(initial["notification_credits"]["paid_admission_available"])
        self.assertEqual(initial["workspace_notification_budget"]["month_limit"], 9)
        self.assertEqual(self.client.patch(
            self.url() + "channels/email/", {"enabled": True}, format="json",
        ).status_code, 400)
        self.assertTrue(self.client.put(
            self.url(), {"enabled": True}, format="json",
        ).data["alert_entitlements"]["settings_enabled"])
        ProjectAlertPolicy.objects.update_or_create(
            project=self.project, defaults={"included_per_hour": 5, "paid_alerts_enabled": True},
        )
        self.assertEqual(self.client.get(self.url()).data["alerts_per_hour"], 1)
        for changes in ({"alerts_per_hour": 5}, {"paid_alerts_enabled": True}):
            self.assertEqual(self.client.patch(self.url(), changes, format="json").status_code, 400)
        for kind in ("webhook", "slack", "discord", "teams", "pagerduty"):
            self.assertEqual(self.client.patch(
                self.url() + f"channels/{kind}/", {"enabled": True}, format="json",
            ).status_code, 400)
        recovery = f"/control/v1/projects/{self.project.pk}/recovery-alerts/"
        RecoveryAlertPreference.objects.create(
            project=self.project, owner=self.owner, enabled=True, enabled_at=timezone.now(),
        )
        with self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)):
            enabled = self.client.put(recovery, {"enabled": True}, format="json")
            self.assertEqual(enabled.status_code, 404)
            disabled = self.client.put(recovery, {"enabled": False}, format="json")
            self.assertFalse(disabled.data["enabled"])
        sibling = Project.objects.create(account=self.account, name="Sibling", slug="sibling")
        FailureAlertPreference.objects.create(project=sibling, owner=self.owner, enabled=True)
        endpoint = Endpoint.objects.create(
            project=sibling, name="Sibling", url="https://receiver.example.net/hook",
        )
        now = datetime(2026, 11, 20, 10, tzinfo=UTC)
        with patch("django.utils.timezone.now", return_value=now):
            queue_failure(self.failed_event().pk)
            for target in (self.endpoint, endpoint):
                event = Event.objects.create(
                    endpoint=target, event_type="terminal", payload={}, status=Event.Status.FAILED,
                )
                self.assertTrue(queue_failure(event.pk))
                self.assertEqual(FailureAlertOutbox.objects.get(event=event).status, "suppressed")
            self.assertEqual(FailureAlertRateWindow.objects.get(
                project=self.project,
            ).paid_reserved_count, 0)
        with patch("django.utils.timezone.now", return_value=now + timedelta(hours=1)):
            event = Event.objects.create(
                endpoint=endpoint, event_type="after-hour", payload={}, status=Event.Status.FAILED,
            )
            self.assertTrue(queue_failure(event.pk))
            self.assertEqual(FailureAlertOutbox.objects.get(event=event).status, "pending")

    def test_paid_settings_stay_locked_until_rule_is_enabled(self):
        self.paid_plan()
        self.assertFalse(self.client.get(self.url()).data["alert_entitlements"]["settings_enabled"])
        self.assertEqual(self.client.patch(
            self.url(), {"alerts_per_hour": 3}, format="json",
        ).status_code, 400)
        self.assertEqual(self.client.patch(
            self.url() + "channels/email/", {"enabled": True}, format="json",
        ).status_code, 400)
        self.assertEqual(self.client.put(
            self.url(), {"enabled": True}, format="json",
        ).status_code, 200)
        self.assertEqual(self.client.patch(
            self.url(), {"alerts_per_hour": 3}, format="json",
        ).data["alerts_per_hour"], 3)
        self.client.put(self.url(), {"enabled": False}, format="json")
        response = self.client.patch(
            self.url() + "channels/email/", {"enabled": False}, format="json",
        )
        self.assertEqual(response.status_code, 200)
        email = next(row for row in response.data["channels"] if row["kind"] == "email")
        self.assertFalse(email["enabled"])
        self.client.put(self.url(), {"enabled": True}, format="json")
        event = self.failed_event()
        queue_failure(event.pk)
        self.assertEqual(FailureAlertOutbox.objects.get(event=event).status, "suppressed")

    def test_external_channel_target_rejects_unsafe_syntax(self):
        from apps.alerts.channels import validate_target
        for kind, url in (
            ("slack", "https://hooks.slack.com.evil.example/services/T/B/S"),
            ("slack", "https://hooks.slack.com/services/T/B/S?secret=1"),
            ("webhook", "http://example.net/"),
            ("webhook", "https://127.0.0.1/"),
            ("webhook", "https://example.net:8443/"),
            ("webhook", "https://user:secret@example.net/"),
        ):
            with self.subTest(kind=kind, url=url), self.assertRaises(ValueError):
                validate_target(kind, url, resolve_dns=False)

    @override_settings(
        HOOKSTRIDE_WEBHOOK_ALERT_PLANS=("team",), WEBHOOK_EGRESS_PROXY="http://proxy:3128",
        WEBHOOK_INGRESS_ENCRYPTION_KEY="a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=",
    )
    def test_custom_notification_signs_safe_body_and_does_not_read_response(self):
        import hashlib
        import hmac
        import json

        from apps.alerts.channels import send_external

        self.paid_plan()
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        secret = "s" * 32
        with patch("apps.alerts.channels.validate_public_webhook_url"):
            result = self.client.put(self.url() + "channel/", {"kind": "webhook",
                "url": "https://example.net/alerts", "secret": secret}, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        queue_failure(self.failed_event().pk)
        outbox = FailureAlertOutbox.objects.get(project=self.project)
        with patch("apps.alerts.channels.post_notification", return_value=204) as post:
            send_external(outbox, _safe_message(outbox), kind="delivery.failed")
            kwargs = post.call_args.kwargs
            self.assertEqual(kwargs["proxy"], "http://proxy:3128")
            body, headers = kwargs["body"], kwargs["headers"]
            signature = hmac.new(
                secret.encode(), headers["X-Hookstride-Timestamp"].encode() + b"." + body,
                hashlib.sha256,
            ).hexdigest()
            self.assertEqual(headers["X-Hookstride-Signature"], "sha256=" + signature)
            self.assertEqual(json.loads(body)["id"], str(outbox.pk))
            self.assertNotIn(b"DO_NOT_EMAIL", body)
            self.assertNotIn(self.owner.email.encode(), body)

    def test_off_by_default_and_nonterminal_events_are_silent(self):
        terminal = self.failed_event()
        pending = self.failed_event(state=Event.Status.PENDING, suffix=".pending")
        self.assertFalse(queue_failure(terminal.pk))
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        self.assertFalse(queue_failure(pending.pk))
        self.assertFalse(FailureAlertOutbox.objects.exists())

    def test_one_failure_cannot_enqueue_twice(self):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        event = self.failed_event()
        self.assertTrue(queue_failure(event.id))
        self.assertFalse(queue_failure(event.id))
        self.assertEqual(FailureAlertOutbox.objects.count(), 1)

    def test_hourly_limit_suppresses_excess_without_double_counting(self):
        self.paid_plan()
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        self.assertEqual(self.client.patch(
            self.url(), {"alerts_per_hour": MAX_PER_PROJECT_HOUR}, format="json",
        ).status_code, 200)
        for i in range(MAX_PER_PROJECT_HOUR + 2):
            self.assertTrue(queue_failure(self.failed_event(suffix=f".{i}").pk))
        self.assertEqual(FailureAlertOutbox.objects.filter(
            status=FailureAlertOutbox.Status.PENDING
        ).count(), MAX_PER_PROJECT_HOUR)
        self.assertEqual(FailureAlertOutbox.objects.filter(
            status=FailureAlertOutbox.Status.SUPPRESSED
        ).count(), 2)

    @override_settings(
        HOOKSTRIDE_PAID_ALERTS_PER_PROJECT_HOUR=2,
        HOOKSTRIDE_PAID_ALERTS_PER_WORKSPACE_HOUR=2,
    )
    def test_paid_credit_pack_is_independent_and_duplicate_safe(self):
        from apps.alerts.credits import PLAN_CODE, credit_snapshot, freeze_refunded_pack
        from apps.alerts.models import NotificationCreditPack, NotificationCreditReservation
        from apps.billing.views import _reconcile_verified_payment
        from apps.controlplane.models import BillingRecord

        sub = self.paid_plan()
        prior = (sub.plan_code, sub.metadata, sub.current_period_end)
        charge = BillingRecord.objects.create(
            subscription=sub, provider="direct", external_id="whr_alert_fixture",
            plan_code=PLAN_CODE, amount_minor=100, currency="GHS",
            status="pending", occurred_at=timezone.now(),
        )
        pack = NotificationCreditPack.objects.create(record=charge, quantity=3)
        payment = {
            "reference": charge.external_id, "amount": 100, "currency": "GHS",
            "status": "success",
        }
        with patch("apps.billing.views._paystack", return_value=payment):
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "succeeded")
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "already")
        sub.refresh_from_db()
        self.assertEqual((sub.plan_code, sub.metadata, sub.current_period_end), prior)
        self.assertEqual(credit_snapshot(self.account.pk)["balance"], 3)
        self.assertEqual(credit_snapshot(self.foreign.account_id)["balance"], 0)
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        for i in range(2):
            queue_failure(self.failed_event(suffix=f".before.{i}").pk)
        self.assertEqual(credit_snapshot(self.account.pk)["balance"], 3)
        self.assertEqual(self.client.patch(
            self.url(), {"paid_alerts_enabled": True}, format="json",
        ).status_code, 200)
        for i in range(3):
            event = self.failed_event(suffix=f".paid.{i}")
            queue_failure(event.pk)
            queue_failure(event.pk)
        pack.refresh_from_db()
        self.assertEqual(pack.remaining, 1)
        self.assertEqual(NotificationCreditReservation.objects.count(), 2)
        self.assertEqual(FailureAlertRateWindow.objects.get(project=self.project).reserved_count, 1)
        self.assertEqual(
            FailureAlertRateWindow.objects.get(project=self.project).paid_reserved_count, 2,
        )
        with transaction.atomic():
            self.assertEqual(freeze_refunded_pack(charge), (True, True))
        self.assertEqual(credit_snapshot(self.account.pk)["balance"], 0)

    @override_settings(PAYSTACK_SECRET_KEY="sandbox-key")
    def test_missing_notification_checkout_never_manufactures_terminal_status(self):
        from apps.alerts.models import NotificationCreditPack
        from apps.billing.renewal import checkout_integration_identity, note_unissued_checkout
        from apps.billing.views import PaystackReferenceNotFound, _reconcile_verified_payment
        from apps.controlplane.models import BillingRecord, ProjectSubscription

        sub, _ = ProjectSubscription.objects.get_or_create(
            project=self.project, defaults={"provider": "direct", "plan_code": "free"},
        )
        identity = checkout_integration_identity()

        def create_charge(suffix, *, issued=False, old=True, same_key=True):
            charge = BillingRecord.objects.create(
                subscription=sub, provider="direct", external_id="whr_alert_" + suffix,
                plan_code="notification_credits", amount_minor=100, currency="GHS",
                status="unverified", occurred_at=timezone.now(),
            )
            if old:
                BillingRecord.objects.filter(pk=charge.pk).update(
                    created_at=timezone.now() - timedelta(hours=25),
                )
            NotificationCreditPack.objects.create(
                record=charge, quantity=10, checkout_issued=issued,
                provider_key_fingerprint=identity if same_key else "other",
            )
            if not issued:
                note_unissued_checkout(charge.external_id, identity if same_key else "other")
            return charge

        eligible = create_charge("eligible")
        excluded = [create_charge("issued", issued=True), create_charge("recent", old=False),
                    create_charge("otherkey", same_key=False)]
        with patch(
            "apps.billing.views._paystack", side_effect=PaystackReferenceNotFound("missing")
        ):
            for charge in [eligible, *excluded]:
                self.assertEqual(_reconcile_verified_payment(charge.external_id), "unverified")
                charge.refresh_from_db()
                self.assertEqual(charge.status, "unverified")
                self.assertEqual(charge.customer_status, "unverified")
                self.assertEqual(charge.checkout_absent_at is not None, charge.pk == eligible.pk)

    @override_settings(PAYSTACK_SECRET_KEY="sandbox-key")
    def test_pending_notification_pack_does_not_block_renewal(self):
        from apps.billing import renewal
        from apps.billing.views import _plan_catalog
        from apps.controlplane.models import BillingRecord, ProjectSubscription

        plan = _plan_catalog()["team"]
        sub, _ = ProjectSubscription.objects.get_or_create(
            project=self.project, defaults={"provider": "direct", "plan_code": "team"},
        )
        sub.plan_code = "team"
        sub.current_period_end = timezone.now() - timedelta(days=1)
        sub.metadata = {"renewal_token": "fixture"}
        sub.save()
        BillingRecord.objects.create(
            subscription=sub, provider="direct", external_id="whr_alert_pending",
            plan_code="notification_credits", amount_minor=100, currency="GHS",
            status="pending", occurred_at=timezone.now(),
        )
        consent = {"amount_minor": plan["amount_minor"], "currency": plan["currency"],
                   "monthly_event_quota": plan["monthly_event_quota"],
                   "owner_id": str(self.owner.pk), "email": self.owner.email,
                   "authorization_code": "AUTH_fixture"}
        with (
            patch.object(renewal, "renewal_available", return_value=True),
            patch.object(renewal, "unseal", return_value=consent),
        ):
            self.assertIsNotNone(renewal.reserve_renewal(sub.pk))

    def test_notification_activity_is_bounded_and_owner_scoped(self):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        for i in range(2):
            queue_failure(self.failed_event(suffix=f".digest.{i}").pk)
        response = self.client.get(self.url() + "activity/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data["hours"]), 24)
        self.assertEqual(response.data["totals"]["pending"], 1)
        self.assertEqual(response.data["totals"]["suppressed"], 1)
        self.assertEqual(response.data["by_kind"]["failure"]["pending"], 1)
        self.assertEqual(response.data["by_kind"]["recovery"]["pending"], 0)
        self.assertNotIn("DO_NOT_EMAIL", str(response.data))
        self.assertEqual(self.client.get(self.url(self.foreign.pk) + "activity/").status_code, 404)
        self.authenticate(self.viewer)
        self.assertEqual(self.client.get(self.url() + "activity/").status_code, 403)

    def test_email_excludes_payload_response_secret_and_endpoint_url(self):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        event = self.failed_event()
        queue_failure(event.pk)
        notice = FailureAlertOutbox.objects.get(event=event)
        serialized = str(_safe_message(notice))
        for secret in (
            "DO_NOT_EMAIL", "NOT_A_REAL_CARD", self.endpoint.url,
            self.endpoint.signing_secret,
        ):
            self.assertNotIn(secret, serialized)
        self.assertIn(str(event.id), serialized)

    def test_pause_cancels_pending_and_resume_does_not_reanimate(self):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        queue_failure(self.failed_event().pk)
        response = self.client.put(self.url(), {"enabled": False}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data["enabled"])
        self.assertEqual(
            FailureAlertOutbox.objects.get().status,
            FailureAlertOutbox.Status.SUPPRESSED,
        )
        resume = self.client.put(self.url(), {"enabled": True}, format="json")
        self.assertEqual(resume.status_code, 200, resume.data)
        self.assertEqual(
            FailureAlertOutbox.objects.get().status,
            FailureAlertOutbox.Status.SUPPRESSED,
        )

    def test_only_owner_can_manage_preferences_and_foreign_project_is_404(self):
        self.assertEqual(self.client.get(self.url(self.foreign.id)).status_code, 404)
        self.authenticate(self.viewer)
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.assertEqual(self.client.put(
            self.url(), {"enabled": True}, format="json",
        ).status_code, 403)

    def test_rejects_arbitrary_recipient_and_invalid_enabled(self):
        for body in (
            {"enabled": True, "recipient_email": "attacker@example.net"},
            {"enabled": "true"}, {"enabled": 1}, {},
        ):
            self.assertEqual(self.client.put(
                self.url(), body, format="json",
            ).status_code, 400)
        self.assertFalse(self.preference.enabled)

    def test_change_of_owner_prevents_queued_notification(self):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        queue_failure(self.failed_event().pk)
        membership = AccountMembership.objects.get(
            account=self.account, user=self.owner
        )
        membership.role = AccountMembership.Role.VIEWER
        membership.save(update_fields=["role"])
        self.assertFalse(owner_is_verified(self.preference))
        with patch("apps.alerts.tasks._send_email") as sender:
            deliver_failure_alerts()
            sender.assert_not_called()
        self.assertEqual(
            FailureAlertOutbox.objects.get().status,
            FailureAlertOutbox.Status.SUPPRESSED,
        )

    def test_reconcile_skips_pre_opt_in_history_before_batch_limit(self):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled", "updated_at"])
        previous = [
            self.failed_event(suffix=f".old{i}").pk for i in range(205)
        ]
        Event.objects.filter(pk__in=previous).update(
            created_at=timezone.now() - timedelta(days=2)
        )
        current = self.failed_event(suffix=".new")
        with patch("apps.alerts.tasks.queue_failure") as enqueue:
            reconcile_failure_alerts()
        enqueue.assert_called_once_with(current.pk)

    @patch("apps.alerts.tasks._send_email")
    def test_send_success_has_single_provider_attempt(self, sender):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        queue_failure(self.failed_event().pk)
        deliver_failure_alerts()
        deliver_failure_alerts()
        sender.assert_called_once()
        self.assertEqual(
            FailureAlertOutbox.objects.get().status,
            FailureAlertOutbox.Status.SENT,
        )

    @patch("apps.alerts.tasks._send_email")
    def test_email_error_is_retried_without_leaking_error(self, sender):
        import httpx
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        queue_failure(self.failed_event().pk)
        sender.side_effect = httpx.ReadTimeout("SECRET_DIAGNOSTIC")
        deliver_failure_alerts()
        row = FailureAlertOutbox.objects.get()
        self.assertEqual(row.status, FailureAlertOutbox.Status.PENDING)
        self.assertEqual(row.attempts, 1)
        self.assertGreater(row.next_attempt_at, timezone.now())
        self.assertNotIn("SECRET_DIAGNOSTIC", str(row.__dict__))

    @patch("apps.alerts.tasks.httpx.post")
    def test_email_worker_keeps_legacy_key_and_distinguishes_durable_paid_slots(self, sender):
        from apps.alerts.tasks import send_test_failure_alert

        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        now = datetime(2026, 12, 6, 9, 10, tzinfo=UTC)
        window = FailureAlertRateWindow.objects.create(
            project=self.project, window_start=now.replace(minute=0),
            test_reserved=True, test_email_count=2,
        )
        args = (str(self.project.pk), str(self.owner.pk), window.pk)
        with (
            patch("apps.alerts.tasks.timezone.now", return_value=now),
            self.settings(RESEND_API_KEY="test", SUPPORT_EMAIL_FROM="support@example.net"),
        ):
            send_test_failure_alert(*args)
            send_test_failure_alert(*args, 2)
            send_test_failure_alert(*args, 2)
            send_test_failure_alert(*args, 3)
            self.preference.enabled = False
            self.preference.save(update_fields=["enabled"])
            send_test_failure_alert(*args, 2)
        legacy = f"hookstride-alert-test-{self.project.pk}-2026120609"
        self.assertEqual(
            [call.kwargs["headers"]["Idempotency-Key"] for call in sender.call_args_list],
            [legacy, f"{legacy}-2", f"{legacy}-2"],
        )

    @patch("apps.alerts.api.send_test_failure_alert.delay")
    def test_test_email_requires_opt_in_and_is_rate_limited(self, enqueue):
        self.assertEqual(self.client.post(self.url() + "test/", {}, format="json").status_code, 400)
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        with self.settings(RESEND_API_KEY="test", SUPPORT_EMAIL_FROM="support@example.net"):
            with self.captureOnCommitCallbacks(execute=True):
                first = self.client.post(self.url() + "test/", {}, format="json")
            self.assertEqual(first.status_code, 202, first.data)
            repeat = self.client.post(self.url() + "test/", {}, format="json")
            self.assertEqual(repeat.status_code, 429)
            self.assertIn("1 per hour", repeat.data["detail"])
        enqueue.assert_called_once()


    @override_settings(
        HOOKSTRIDE_WORKSPACE_ALERTS_PER_HOUR=None,
        HOOKSTRIDE_WORKSPACE_ALERTS_PER_MONTH=1,
    )
    def test_paid_plans_do_not_inherit_the_free_monthly_alert_ceiling(self):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        plan = self.paid_plan()
        now = datetime(2026, 12, 6, 9, tzinfo=UTC)
        for offset, code in enumerate(("team", "flex")):
            with (
                self.subTest(plan=code),
                patch("django.utils.timezone.now", return_value=now + timedelta(hours=offset)),
            ):
                plan.plan_code = code
                plan.save(update_fields=["plan_code"])
                self.authenticate(self.owner)
                self.assertEqual(self.client.patch(
                    self.url(), {"alerts_per_hour": 3}, format="json",
                ).status_code, 200)
                self.assertIsNone(workspace_budget_snapshot(self.account.pk))
                for event in range(4):
                    queue_failure(self.failed_event(suffix=f".{code}.{event}").pk)
                self.assertEqual(FailureAlertRateWindow.objects.get(
                    project=self.project, window_start=now + timedelta(hours=offset),
                ).reserved_count, 3)
        self.assertEqual(FailureAlertOutbox.objects.filter(
            status=FailureAlertOutbox.Status.PENDING,
        ).count(), 6)

    def test_configurable_limit_is_shared_and_never_resets_current_hour(self):
        self.paid_plan()
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        self.assertEqual(self.client.get(self.url()).data["alerts_per_hour"], 1)
        queue_failure(self.failed_event(suffix=".one").pk)
        queue_failure(self.failed_event(suffix=".two").pk)
        self.assertEqual(FailureAlertOutbox.objects.filter(
            status=FailureAlertOutbox.Status.PENDING,
        ).count(), 1)
        for value in (0, 6, True, 1.5, "3", None):
            self.assertEqual(self.client.patch(
                self.url(), {"alerts_per_hour": value}, format="json",
            ).status_code, 400)
        for limit in (2, 1, 2):
            self.assertEqual(self.client.patch(
                self.url(), {"alerts_per_hour": limit}, format="json",
            ).data["alerts_per_hour"], limit)
        queue_failure(self.failed_event(suffix=".three").pk)
        queue_failure(self.failed_event(suffix=".four").pk)
        self.assertEqual(FailureAlertRateWindow.objects.get(project=self.project).reserved_count, 2)
        self.assertEqual(FailureAlertOutbox.objects.filter(
            status=FailureAlertOutbox.Status.PENDING,
        ).count(), 2)
        self.preference.refresh_from_db()
        self.assertTrue(self.preference.enabled)
        self.assertEqual(self.client.patch(
            self.url(self.foreign.pk), {"alerts_per_hour": 2}, format="json",
        ).status_code, 404)
        self.authenticate(self.viewer)
        self.assertEqual(self.client.patch(
            self.url(), {"alerts_per_hour": 2}, format="json",
        ).status_code, 403)

    @patch("apps.alerts.api.send_test_failure_alert.delay")
    def test_paid_test_email_does_not_consume_real_alert_allowance(self, enqueue):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        now = datetime(2026, 12, 6, 9, tzinfo=UTC)
        with self.settings(RESEND_API_KEY="test", SUPPORT_EMAIL_FROM="support@example.net"):
            for offset, plan in enumerate(("team", "flex")):
                with (
                    self.subTest(plan=plan),
                    patch("django.utils.timezone.now", return_value=now + timedelta(hours=offset)),
                ):
                    self.paid_plan(plan)
                    self.authenticate(self.owner)
                    enqueue.reset_mock()
                    queue_failure(self.failed_event(suffix=f".{plan}").pk)
                    for _ in range(5):
                        with self.captureOnCommitCallbacks(execute=True):
                            response = self.client.post(self.url() + "test/", {}, format="json")
                        self.assertEqual(response.status_code, 202, response.data)
                    rejected = self.client.post(self.url() + "test/", {}, format="json")
                    self.assertEqual(rejected.status_code, 429)
                    self.assertIn("5 per hour", rejected.data["detail"])
                    counter = FailureAlertRateWindow.objects.get(
                        project=self.project, window_start=now + timedelta(hours=offset),
                    )
                    self.assertEqual(counter.reserved_count, 1)
                    self.assertEqual(counter.test_email_count, 5)
                    self.assertEqual(
                        [call.args[3:] for call in enqueue.call_args_list],
                        [(), (2,), (3,), (4,), (5,)],
                    )

    @override_settings(
        HOOKSTRIDE_WORKSPACE_ALERTS_PER_HOUR=1,
        HOOKSTRIDE_WORKSPACE_ALERTS_PER_MONTH=2,
    )
    @patch("apps.alerts.api.send_test_failure_alert.delay")
    def test_workspace_ceiling_spans_projects_tests_and_utc_boundaries(self, enqueue):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        sibling = Project.objects.create(account=self.account, name="Sibling", slug="sibling")
        FailureAlertPreference.objects.create(project=sibling, owner=self.owner, enabled=True)
        endpoint = Endpoint.objects.create(
            project=sibling, name="Sibling", url="https://receiver.example.net/hook",
        )
        now = datetime(2026, 11, 20, 10, tzinfo=UTC)
        def failure():
            return Event.objects.create(
                endpoint=endpoint, event_type="fixture", status="failed", payload={},
            )

        with patch("django.utils.timezone.now", return_value=now):
            self.authenticate(self.owner)
            queue_failure(self.failed_event().pk)
            queue_failure(failure().pk)
            self.assertEqual(
                FailureAlertOutbox.objects.filter(project=sibling).get().status,
                FailureAlertOutbox.Status.SUPPRESSED,
            )
            # Archiving does not free reserved notification volume.
            Project.objects.filter(pk=self.project.pk).update(is_active=False)
            snapshot = self.client.get(self.url(sibling.pk)).data["workspace_notification_budget"]
            self.assertEqual((snapshot["hour_reserved"], snapshot["month_reserved"]), (1, 1))
            with self.settings(RESEND_API_KEY="test", SUPPORT_EMAIL_FROM="support@example.net"):
                self.assertEqual(self.client.post(
                    self.url(sibling.pk) + "test/", {}, format="json",
                ).status_code, 429)
        with patch("django.utils.timezone.now", return_value=now + timedelta(hours=1)):
            queue_failure(failure().pk)
        with patch("django.utils.timezone.now", return_value=now + timedelta(hours=2)):
            queue_failure(failure().pk)
            snapshot = workspace_budget_snapshot(self.account.pk)
            self.assertEqual((snapshot["hour_reserved"], snapshot["month_reserved"]), (0, 2))
        with patch("django.utils.timezone.now", return_value=datetime(2026, 12, 1, tzinfo=UTC)):
            queue_failure(failure().pk)
            self.assertEqual(
                workspace_budget_snapshot(self.account.pk)["month_reserved"], 1,
            )
        enqueue.assert_not_called()

    @override_settings(HOOKSTRIDE_WORKSPACE_ALERTS_PER_HOUR=1)
    def test_workspace_budget_is_tenant_scoped(self):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        queue_failure(self.failed_event().pk)
        FailureAlertPreference.objects.create(
            project=self.foreign, owner=self.other, enabled=True,
        )
        endpoint = Endpoint.objects.create(
            project=self.foreign, name="Other", url="https://receiver.example.net/hook",
        )
        event = Event.objects.create(
            endpoint=endpoint, event_type="fixture", status="failed", payload={},
        )
        queue_failure(event.pk)
        self.assertEqual(
            FailureAlertOutbox.objects.get(event=event).status, FailureAlertOutbox.Status.PENDING,
        )


@override_settings(HOOKSTRIDE_WORKSPACE_ALERTS_PER_HOUR=1)
class WorkspaceAlertConcurrencyTests(TransactionTestCase):
    def test_two_projects_cannot_reserve_same_last_slot(self):
        if connection.vendor != "postgresql":
            self.skipTest("Row lock requires PostgreSQL.")
        account = Account.objects.create(name="Budget", slug="alert-budget")
        first = Project.objects.create(account=account, name="First", slug="first")
        second = Project.objects.create(account=account, name="Second", slug="second")
        barrier = Barrier(2)
        def reserve(project_id):
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                with transaction.atomic():
                    counter, limit = locked_window(project_id)
                    if counter.reserved_count >= limit:
                        return False
                    counter.reserved_count += 1
                    counter.save(update_fields=["reserved_count"])
                    return True
            finally:
                close_old_connections()
        now = datetime(2026, 11, 20, 10, tzinfo=UTC)
        with (
            patch("django.utils.timezone.now", return_value=now),
            ThreadPoolExecutor(2) as workers,
        ):
            outcomes = list(workers.map(reserve, [first.pk, second.pk]))
            self.assertCountEqual(outcomes, [True, False])
        self.assertEqual(
            sum(FailureAlertRateWindow.objects.values_list("reserved_count", flat=True)), 1,
        )


    @override_settings(
        HOOKSTRIDE_WORKSPACE_ALERTS_PER_HOUR=4,
        HOOKSTRIDE_WORKSPACE_ALERTS_PER_MONTH=100,
        HOOKSTRIDE_PAID_ALERTS_PER_PROJECT_HOUR=3,
        HOOKSTRIDE_PAID_ALERTS_PER_WORKSPACE_HOUR=12,
    )
    def test_paid_pack_contention_across_six_projects_and_duplicate_events(self):
        """192 admission attempts cannot spend a seven-credit pack twice."""
        self._exercise_credit_contention("team")

    @override_settings(
        HOOKSTRIDE_WORKSPACE_ALERTS_PER_HOUR=4,
        HOOKSTRIDE_WORKSPACE_ALERTS_PER_MONTH=100,
        HOOKSTRIDE_PAID_ALERTS_PER_PROJECT_HOUR=3,
        HOOKSTRIDE_PAID_ALERTS_PER_WORKSPACE_HOUR=12,
    )
    def test_free_workspace_cannot_spend_pack_under_contention(self):
        self._exercise_credit_contention("free")

    def _exercise_credit_contention(self, plan):
        if connection.vendor != "postgresql":
            self.skipTest("Paid admission contention requires PostgreSQL.")
        from apps.alerts.models import (
            NotificationCreditPack,
            NotificationCreditReservation,
            ProjectAlertPolicy,
        )
        from apps.controlplane.models import BillingRecord, ProjectSubscription

        account = Account.objects.create(name="Paid load", slug="paid-load")
        owner = get_user_model().objects.create_user(
            username="paid-load@example.net", email="paid-load@example.net",
        )
        AccountMembership.objects.create(
            account=account, user=owner, role=AccountMembership.Role.OWNER,
        )
        projects = [
            Project.objects.create(account=account, name=f"Project {i}", slug=f"project-{i}")
            for i in range(6)
        ]
        # A credit pack alone cannot upgrade a Free workspace.
        subscription, _ = ProjectSubscription.objects.update_or_create(
            project=projects[0], defaults={"provider": "direct", "plan_code": plan},
        )
        original_plan = (subscription.plan_code, subscription.metadata)
        charge = BillingRecord.objects.create(
            subscription=subscription, provider="direct", external_id="whr_alert_load",
            plan_code="notification_credits", amount_minor=100, currency="GHS",
            status="succeeded", occurred_at=timezone.now(),
        )
        pack = NotificationCreditPack.objects.create(record=charge, quantity=7, remaining=7)
        endpoints = []
        for project in projects:
            FailureAlertPreference.objects.create(project=project, owner=owner, enabled=True)
            ProjectAlertPolicy.objects.create(project=project, paid_alerts_enabled=True)
            endpoints.append(Endpoint.objects.create(
                project=project, name="Fixture", url="https://receiver.example.net/hook",
            ))
        events = [
            Event.objects.create(
                endpoint=endpoints[i % len(endpoints)], event_type=f"load.{i}",
                status=Event.Status.FAILED, payload={},
            )
            for i in range(96)
        ]
        event_ids = [event.pk for event in events]
        attempts = event_ids + event_ids
        barrier = Barrier(12)

        def admit(item):
            index, event_id = item
            close_old_connections()
            try:
                if index < 12:
                    barrier.wait(timeout=15)
                queue_failure(event_id)
            finally:
                connection.close()

        now = datetime(2026, 11, 20, 10, tzinfo=UTC)
        with (
            patch("django.utils.timezone.now", return_value=now),
            ThreadPoolExecutor(max_workers=12) as workers,
        ):
            list(workers.map(admit, enumerate(attempts), timeout=120))

        pack.refresh_from_db()
        subscription.refresh_from_db()
        if plan == "free":
            self.assertEqual(pack.remaining, 7)
            self.assertFalse(NotificationCreditReservation.objects.filter(pack=pack).exists())
            outbox = FailureAlertOutbox.objects.filter(project__account=account)
            self.assertEqual(outbox.count(), 96)
            self.assertEqual(outbox.filter(status=FailureAlertOutbox.Status.PENDING).count(), 1)
            self.assertEqual(outbox.filter(status=FailureAlertOutbox.Status.SUPPRESSED).count(), 95)
            return
        self.assertEqual(pack.remaining, 0)
        self.assertEqual((subscription.plan_code, subscription.metadata), original_plan)
        reservations = NotificationCreditReservation.objects.filter(pack=pack)
        self.assertEqual(reservations.count(), 7)
        self.assertEqual(reservations.values("outbox_id").distinct().count(), 7)
        counters = list(FailureAlertRateWindow.objects.filter(project__account=account))
        self.assertEqual(sum(row.reserved_count for row in counters), 4)
        self.assertEqual(sum(row.paid_reserved_count for row in counters), 7)
        self.assertTrue(all(row.paid_reserved_count <= 3 for row in counters))
        outbox = FailureAlertOutbox.objects.filter(project__account=account)
        self.assertEqual(outbox.count(), 96)
        self.assertEqual(outbox.filter(status=FailureAlertOutbox.Status.PENDING).count(), 11)
        self.assertEqual(outbox.filter(status=FailureAlertOutbox.Status.SUPPRESSED).count(), 85)


if __name__ == "__main__":
    import unittest
    unittest.main()
