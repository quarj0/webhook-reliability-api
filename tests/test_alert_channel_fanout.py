"""One reservation and independent, revision-bound alerts per enabled channel."""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.alerts.models import (
    AlertChannelDelivery,
    FailureAlertOutbox,
    FailureAlertPreference,
    FailureAlertRateWindow,
    ProjectAlertChannel,
    ProjectAlertChannelMode,
)
from apps.alerts.tasks import deliver_failure_alerts, queue_failure
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project

DISCORD_URL = "https://discord.com/api/webhooks/123456789012345678/" + "test" * 8
SLACK_URL = "https://hooks.slack.com/services/T123/B456/Secret123"


@override_settings(
    HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False,
    HOOKSTRIDE_SLACK_ALERT_PLANS=("team",), HOOKSTRIDE_WEBHOOK_ALERT_PLANS=("team",),
    WEBHOOK_EGRESS_PROXY="http://proxy:3128",
    WEBHOOK_INGRESS_ENCRYPTION_KEY="a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=",
)
class AlertChannelFanoutTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(
            username="alert-owner@example.net", email="alert-owner@example.net",
        )
        account = Account.objects.create(name="Alert fanout", slug="alert-fanout")
        self.project = Project.objects.create(account=account, name="Alerts", slug="alerts")
        ProjectSubscription.objects.update_or_create(
            project=self.project, defaults={"provider": "direct", "plan_code": "team"},
        )
        AccountMembership.objects.create(
            account=account, user=self.owner, role=AccountMembership.Role.OWNER,
        )
        UserMFA.objects.create(
            user=self.owner, encrypted_secret="test-only", confirmed_at=timezone.now(),
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="User destination", url="https://receiver.example.net",
        )
        FailureAlertPreference.objects.create(project=self.project, owner=self.owner, enabled=True)
        _, raw = ControlToken.issue(
            user=self.owner, name="Tests", expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
        self.base = f"/control/v1/projects/{self.project.pk}/alerts/"

    def failed_event(self, *, terminal_http_failure_status=None):
        return Event.objects.create(
            endpoint=self.endpoint, event_type="test.failure", payload={"secret": "never deliver"},
            status=Event.Status.FAILED,
            terminal_http_failure_status=terminal_http_failure_status,
        )

    def channels(self, response):
        self.assertEqual(response.status_code, 200, response.data)
        return {row["kind"]: row for row in response.data["channels"]}

    def configure_discord(self):
        with patch("apps.alerts.fanout_settings.validate_public_webhook_url"):
            result = self.client.put(
                self.base + "channels/discord/", {"url": DISCORD_URL}, format="json",
            )
        self.assertNotIn(DISCORD_URL, str(result.data))
        return self.channels(result)

    def set_enabled(self, kind, enabled):
        return self.channels(self.client.patch(
            self.base + f"channels/{kind}/", {"enabled": enabled}, format="json",
        ))

    def test_transition_preserves_existing_selection_and_rejects_stale_writers(self):
        with patch("apps.alerts.channels.validate_public_webhook_url"):
            response = self.client.put(
                self.base + "channel/", {"kind": "slack", "url": SLACK_URL}, format="json",
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ProjectAlertChannelMode.objects.filter(project=self.project).exists())
        before = self.channels(self.client.get(self.base + "channels/"))
        self.assertEqual({kind for kind, row in before.items() if row["enabled"]}, {"slack"})

        transitioned = self.configure_discord()
        self.assertEqual(
            set(transitioned), {"email", "webhook", "slack", "discord", "teams", "pagerduty"},
        )
        self.assertEqual({kind for kind, row in transitioned.items() if row["enabled"]}, {"slack"})
        self.assertTrue(transitioned["discord"]["configured"])
        self.assertNotIn("Secret123", ProjectAlertChannel.objects.get(
            project=self.project, kind="slack",
        ).ciphertext)
        response = self.client.put(self.base + "channel/", {"kind": "email"}, format="json")
        self.assertEqual(response.status_code, 400)

    @override_settings(RESEND_API_KEY="fixture", SUPPORT_EMAIL_FROM="alerts@example.test")
    def test_first_channel_receipt_records_evidence_with_no_parent_attempt(self):
        from uuid import uuid4

        import httpx

        from apps.billing.credit_hold_notices import (
            _provider_identity,
            _record_tick,
            worker_evidence_ready,
        )

        self.configure_discord()
        self.set_enabled("discord", True)
        event = self.failed_event()
        self.assertTrue(queue_failure(event.pk))
        _record_tick(timezone.now(), identity=_provider_identity())
        self.assertFalse(worker_evidence_ready())
        receipt = httpx.Response(
            200, json={"id": str(uuid4())}, request=httpx.Request("POST", "https://example.test"),
        )
        with (
            patch("apps.alerts.fanout_worker.send_configured_external"),
            patch("apps.alerts.tasks.httpx.post", return_value=receipt) as provider,
        ):
            deliver_failure_alerts()
        provider.assert_called_once()
        parent = FailureAlertOutbox.objects.get(event=event)
        self.assertEqual(parent.attempts, 0)
        email = AlertChannelDelivery.objects.get(failure=parent, channel_kind="email")
        self.assertEqual(email.attempts, 1)
        self.assertTrue(worker_evidence_ready())

    def test_cap_and_retry_apply_once_per_logical_alert(self):
        self.configure_discord()
        self.set_enabled("discord", True)
        event = self.failed_event()
        self.assertTrue(queue_failure(event.pk))
        self.assertFalse(queue_failure(event.pk))
        outbox = FailureAlertOutbox.objects.get(event=event)
        self.assertEqual(outbox.channel_kind, "multi")
        self.assertEqual(set(AlertChannelDelivery.objects.filter(failure=outbox)
                             .values_list("channel_kind", flat=True)), {"email", "discord"})
        self.assertEqual(FailureAlertRateWindow.objects.get(project=self.project).reserved_count, 1)

        with (
            patch("apps.alerts.fanout_worker.send_configured_external", side_effect=RuntimeError)
            as discord,
            patch("apps.alerts.tasks._send_email") as email,
        ):
            deliver_failure_alerts()
            self.assertEqual(email.call_count, 1)
            self.assertEqual(discord.call_count, 1)
        redispatch = AlertChannelDelivery.objects.get(failure=outbox, channel_kind="discord")
        self.assertEqual(redispatch.status, "pending")
        redispatch.next_attempt_at = timezone.now() - timedelta(seconds=1)
        redispatch.save(update_fields=["next_attempt_at"])
        with (
            patch("apps.alerts.fanout_worker.send_configured_external") as discord,
            patch("apps.alerts.tasks._send_email") as email,
        ):
            deliver_failure_alerts()
            discord.assert_called_once()
            email.assert_not_called()
        outbox.refresh_from_db()
        self.assertEqual(outbox.status, "sent")
        self.assertEqual(FailureAlertRateWindow.objects.get(project=self.project).reserved_count, 1)

    def test_old_uncertain_email_retry_exhausts_without_blocking_other_channels(self):
        self.configure_discord()
        self.set_enabled("discord", True)
        self.assertTrue(queue_failure(self.failed_event().pk))
        outbox = FailureAlertOutbox.objects.get()
        AlertChannelDelivery.objects.filter(failure=outbox, channel_kind="email").update(
            attempts=1, created_at=timezone.now()-timedelta(hours=25),
            next_attempt_at=timezone.now()-timedelta(seconds=1),
        )
        with (
            patch("apps.alerts.fanout_worker.send_configured_external") as post,
            patch("apps.alerts.tasks._send_email") as email,
        ):
            deliver_failure_alerts()
            email.assert_not_called()
            post.assert_called_once()
        self.assertEqual(dict(AlertChannelDelivery.objects.filter(failure=outbox).values_list(
            "channel_kind", "status",
        )), {"email": "exhausted", "discord": "sent"})
        self.assertEqual(FailureAlertRateWindow.objects.get(project=self.project).reserved_count, 1)

    def test_failure_fanout_does_not_send_after_lease_is_lost(self):
        from apps.alerts.fanout_worker import _authorize

        self.configure_discord()
        self.set_enabled("discord", True)
        self.set_enabled("email", False)
        event = self.failed_event()
        self.assertTrue(queue_failure(event.pk))
        delivery = AlertChannelDelivery.objects.get(failure__event=event)

        def authorize(row, parent, **kwargs):
            config = _authorize(row, parent, **kwargs)
            if row.status == FailureAlertOutbox.Status.SENDING:
                AlertChannelDelivery.objects.filter(pk=row.pk).update(
                    status=FailureAlertOutbox.Status.SENT,
                    lease_id=None, lease_until=None, sent_at=timezone.now(),
                )
            return config

        with (
            patch("apps.alerts.fanout_worker._authorize", side_effect=authorize),
            patch("apps.alerts.fanout_worker.send_configured_external") as post,
        ):
            deliver_failure_alerts()
            post.assert_not_called()
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, FailureAlertOutbox.Status.SENT)

    def test_paid_admission_invoked_once_and_never_again_on_retry(self):
        self.configure_discord()
        self.set_enabled("discord", True)
        self.assertTrue(queue_failure(self.failed_event().pk))
        event = self.failed_event()

        def allow_paid(counter, parent):
            parent.status = FailureAlertOutbox.Status.PENDING
            parent.save(update_fields=["status"])
            return True

        with patch(
            "apps.alerts.fanout_worker.reserve_paid_notification", side_effect=allow_paid,
        ) as paid:
            self.assertTrue(queue_failure(event.pk))
            self.assertFalse(queue_failure(event.pk))
            paid.assert_called_once()
        self.assertEqual(AlertChannelDelivery.objects.filter(failure__event=event).count(), 2)

    def test_switching_off_and_back_on_does_not_reactivate_queued_work(self):
        self.configure_discord()
        self.set_enabled("discord", True)
        self.set_enabled("email", False)
        event = self.failed_event()
        self.assertTrue(queue_failure(event.pk))
        self.set_enabled("discord", False)
        self.set_enabled("discord", True)
        with patch("apps.alerts.fanout_worker.send_configured_external") as post:
            deliver_failure_alerts()
            post.assert_not_called()
        delivery = AlertChannelDelivery.objects.get(failure__event=event)
        self.assertEqual(delivery.status, "suppressed")

    def test_owner_change_does_not_silently_disable_the_existing_email_recipient(self):
        second = get_user_model().objects.create_user(
            username="other-owner@example.net", email="other-owner@example.net",
        )
        AccountMembership.objects.create(
            account=self.project.account, user=second, role=AccountMembership.Role.OWNER,
        )
        UserMFA.objects.create(
            user=second, encrypted_secret="test-only", confirmed_at=timezone.now(),
        )
        _, raw = ControlToken.issue(
            user=second, name="Tests", expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
        # The current failure recipient belongs to another owner. Their consent
        # cannot unlock this owner's settings, but independent recovery opt-in can.
        denied = self.client.put(
            self.base + "channels/discord/", {"url": DISCORD_URL}, format="json",
        )
        self.assertEqual(denied.status_code, 400)
        self.assertFalse(ProjectAlertChannelMode.objects.filter(project=self.project).exists())
        with self.settings(
            GO_RECOVERY_ALERTS_ENABLED=True, GO_DASHBOARD_PROJECT_ID=str(self.project.pk),
        ):
            recovery_url = f"/control/v1/projects/{self.project.pk}/recovery-alerts/"
            response = self.client.put(recovery_url, {"enabled": True}, format="json")
            self.assertEqual(response.status_code, 200, response.data)
            self.configure_discord()
            self.set_enabled("discord", True)
        event = self.failed_event()
        self.assertTrue(queue_failure(event.pk))
        delivery = AlertChannelDelivery.objects.get(failure__event=event)
        self.assertEqual(delivery.channel_kind, "email")
        self.assertEqual(delivery.failure.owner, self.owner)

    def test_ignored_issue_suppresses_pending_channels_without_another_reservation(self):
        self.configure_discord()
        self.set_enabled("discord", True)
        event = self.failed_event(terminal_http_failure_status=503)
        DeliveryAttempt.objects.create(event=event, attempt_number=1, status_code=503)
        self.assertTrue(queue_failure(event.pk))
        notice = FailureAlertOutbox.objects.get(event=event)
        self.assertEqual(AlertChannelDelivery.objects.filter(failure=notice).count(), 2)
        response = self.client.patch(
            self.base + f"issues/{notice.pk}/", {"action": "ignore"}, format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        repeated = self.failed_event(terminal_http_failure_status=503)
        DeliveryAttempt.objects.create(event=repeated, attempt_number=1, status_code=503)
        with patch("apps.alerts.fanout_worker.reserve_paid_notification") as paid:
            self.assertTrue(queue_failure(repeated.pk))
            paid.assert_not_called()
        self.assertFalse(AlertChannelDelivery.objects.filter(failure__event=repeated).exists())
        self.assertEqual(FailureAlertRateWindow.objects.get(project=self.project).reserved_count, 1)
        with (
            patch("apps.alerts.fanout_worker.send_configured_external") as post,
            patch("apps.alerts.tasks._send_email") as email,
        ):
            deliver_failure_alerts()
            post.assert_not_called()
            email.assert_not_called()
        states = AlertChannelDelivery.objects.filter(failure=notice).values_list(
            "status", flat=True,
        )
        self.assertEqual(list(states), ["suppressed", "suppressed"])

    def test_independent_channel_rules_delete_and_restore(self):
        from apps.alerts.fanout_settings import email_tests_allowed

        FailureAlertPreference.objects.filter(project=self.project).update(enabled=False)
        channels = self.base + "channels/"
        failure = {"failure": True, "recovery": False}
        recovery = {"failure": False, "recovery": True}
        with patch("apps.alerts.fanout_settings.validate_public_webhook_url"):
            saved = self.channels(self.client.put(
                channels + "discord/", {"url": DISCORD_URL, **failure}, format="json",
            ))
        self.assertTrue(saved["discord"]["enabled"])
        self.assertFalse(saved["email"]["failure"])
        with patch("apps.alerts.recovery_tasks.available", return_value=True):
            saved = self.channels(self.client.patch(channels + "email/", recovery, format="json"))
        self.assertTrue(saved["email"]["recovery"])
        self.assertFalse(saved["discord"]["recovery"])
        self.assertTrue(queue_failure(self.failed_event().pk))
        self.assertEqual(AlertChannelDelivery.objects.get().channel_kind, "discord")
        saved = self.channels(self.client.patch(
            channels + "email/", {"remove": True}, format="json",
        ))
        self.assertFalse(saved["email"]["configured"])
        self.assertFalse(email_tests_allowed(self.project.pk, self.owner.pk))
        self.assertTrue(saved["discord"]["failure"])
        self.assertEqual(
            AlertChannelDelivery.objects.get().status, FailureAlertOutbox.Status.PENDING,
        )
        self.channels(self.client.patch(channels + "discord/", recovery, format="json"))
        saved = self.channels(self.client.patch(channels + "email/", failure, format="json"))
        self.assertEqual(AlertChannelDelivery.objects.get().status,
                         FailureAlertOutbox.Status.SUPPRESSED)
        self.assertTrue(saved["email"]["failure"])
        self.assertFalse(saved["discord"]["failure"])
        self.assertTrue(saved["discord"]["recovery"])
