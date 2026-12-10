"""Security and deduplication tests for opt-in terminal failure notifications."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import httpx
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.alerts.models import FailureAlertOutbox, FailureAlertPreference, FailureAlertRateWindow
from apps.alerts.tasks import (
    MAX_PER_PROJECT_HOUR,
    _safe_message,
    deliver_failure_alerts,
    owner_is_verified,
    queue_failure,
    reconcile_failure_alerts,
    send_test_failure_alert,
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

    def url(self, project=None):
        return f"/control/v1/projects/{project or self.project.pk}/alerts/"

    def failed_event(self, *, state=Event.Status.FAILED, suffix=""):
        return Event.objects.create(
            endpoint=self.endpoint, event_type="test.failed" + suffix,
            payload={"credit_card": "NOT_A_REAL_CARD", "secret": "DO_NOT_EMAIL"},
            status=state,
        )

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
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        for i in range(MAX_PER_PROJECT_HOUR + 2):
            self.assertTrue(queue_failure(self.failed_event(suffix=f".{i}").pk))
        self.assertEqual(FailureAlertOutbox.objects.filter(
            status=FailureAlertOutbox.Status.PENDING
        ).count(), MAX_PER_PROJECT_HOUR)
        self.assertEqual(FailureAlertOutbox.objects.filter(
            status=FailureAlertOutbox.Status.SUPPRESSED
        ).count(), 2)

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
    def test_worker_keeps_legacy_test_key_and_requires_scoped_paid_reservation(self, provider):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        hour = datetime(2026, 12, 8, 8, tzinfo=UTC)
        row = FailureAlertRateWindow.objects.create(
            project=self.project, window_start=hour, test_email_count=2,
        )
        foreign = FailureAlertRateWindow.objects.create(
            project=self.foreign, window_start=hour, test_email_count=5,
        )
        args = [str(self.project.pk), str(self.owner.pk)]
        with (
            self.settings(RESEND_API_KEY="test", SUPPORT_EMAIL_FROM="support@example.net"),
            patch("apps.alerts.tasks.timezone.now", return_value=hour + timedelta(minutes=1)),
        ):
            send_test_failure_alert(*args)
            send_test_failure_alert(*args, row.pk, 1)
            send_test_failure_alert(*args, row.pk, 2)
            send_test_failure_alert(*args, row.pk, 3)
            send_test_failure_alert(*args, foreign.pk, 2)
        with (
            self.settings(RESEND_API_KEY="test", SUPPORT_EMAIL_FROM="support@example.net"),
            patch("apps.alerts.tasks.timezone.now", return_value=hour + timedelta(hours=1)),
        ):
            send_test_failure_alert(*args, row.pk, 2)
        ids = [call.kwargs["headers"]["Idempotency-Key"] for call in provider.call_args_list]
        legacy = f"hookstride-alert-test-{self.project.pk}-2026120808"
        self.assertEqual(ids, [legacy, legacy, legacy + "-2"])
        self.assertEqual(
            provider.call_args.kwargs["json"]["to"], [self.owner.email],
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
            self.assertEqual(self.client.post(
                self.url() + "test/", {}, format="json",
            ).status_code, 429)
        enqueue.assert_called_once()

    @patch("apps.alerts.api.send_test_failure_alert.delay")
    def test_paid_tests_are_bounded_and_independent_of_real_alerts(self, enqueue):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        hour = timezone.now().astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        subscription = ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team",
            current_period_end=hour + timedelta(days=1),
        )
        with self.settings(RESEND_API_KEY="test", SUPPORT_EMAIL_FROM="support@example.net"):
            for offset, plan in enumerate(("team", "flex")):
                subscription.plan_code = plan
                subscription.save(update_fields=["plan_code"])
                now = hour + timedelta(hours=offset, minutes=5)
                with (
                    self.subTest(plan=plan),
                    patch("apps.alerts.api.timezone.now", return_value=now),
                ):
                    self.authenticate(self.owner)
                    enqueue.reset_mock()
                    self.assertTrue(queue_failure(self.failed_event(suffix=f".{plan}").pk))
                    for _ in range(5):
                        with self.captureOnCommitCallbacks(execute=True):
                            result = self.client.post(self.url() + "test/")
                            self.assertEqual(result.status_code, 202, result.data)
                    limited = self.client.post(self.url() + "test/")
                    self.assertEqual(limited.status_code, 429)
                    self.assertIn("5 per hour", limited.data["detail"])
                    counter = FailureAlertRateWindow.objects.get(
                        project=self.project, window_start=now.replace(minute=0),
                    )
                    self.assertEqual(counter.reserved_count, 1)
                    self.assertEqual(counter.test_email_count, 5)
                    self.assertEqual(
                        [entry.args[2:] for entry in enqueue.call_args_list],
                        [(counter.pk, ordinal) for ordinal in range(1, 6)],
                    )


    def test_paid_test_email_reaches_disposable_inbox_and_failure_outbox_still_sends(self):
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team",
            current_period_end=timezone.now() + timedelta(days=1),
        )
        inbox = {}

        def accept_email(request):
            self.assertEqual(str(request.url), "https://api.resend.com/emails")
            self.assertEqual(request.headers["Authorization"], "Bearer disposable-test")
            payload = json.loads(request.content)
            self.assertEqual(payload["to"], [self.owner.email])
            key = request.headers["Idempotency-Key"]
            inbox.setdefault(key, payload)
            return httpx.Response(200, json={"id": "disposable-inbox-receipt"})

        def run_worker(*args):
            result = send_test_failure_alert.apply(args=args, throw=True)
            self.assertTrue(result.successful())

        hour = datetime(2026, 12, 8, 8, 5, tzinfo=UTC)
        with (
            self.settings(
                RESEND_API_KEY="disposable-test", SUPPORT_EMAIL_FROM="support@example.net",
            ),
            patch("apps.alerts.tasks.timezone.now", return_value=hour),
            httpx.Client(transport=httpx.MockTransport(accept_email)) as isolated_mail,
            patch("apps.alerts.tasks.httpx.post", side_effect=isolated_mail.post),
            patch("apps.alerts.api.send_test_failure_alert.delay", side_effect=run_worker),
        ):
            self.authenticate(self.owner)
            event = self.failed_event()
            self.assertTrue(queue_failure(event.pk))
            for _ in range(5):
                with self.captureOnCommitCallbacks(execute=True):
                    self.assertEqual(self.client.post(self.url() + "test/").status_code, 202)
            self.assertEqual(self.client.post(self.url() + "test/").status_code, 429)
            deliver_failure_alerts.apply(throw=True)

        key = f"hookstride-alert-test-{self.project.pk}-2026120808"
        tests = [inbox[key], *(inbox[f"{key}-{slot}"] for slot in range(2, 6))]
        for message in tests:
            self.assertIn("test notification", message["subject"])
            self.assertNotIn(str(event.pk), message["text"])
        outbox = FailureAlertOutbox.objects.get(event=event)
        self.assertEqual(outbox.status, FailureAlertOutbox.Status.SENT)
        self.assertIn(str(event.pk), inbox[f"hookstride-terminal-failure-{outbox.pk}"]["text"])
        self.assertEqual(len(inbox), 6)

    @patch("apps.alerts.api.send_test_failure_alert.delay")
    def test_expired_team_does_not_use_paid_test_slots(self, enqueue):
        ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team",
            current_period_end=timezone.now() - timedelta(minutes=1),
        )
        self.preference.enabled = True
        self.preference.save(update_fields=["enabled"])
        with self.settings(RESEND_API_KEY="test", SUPPORT_EMAIL_FROM="support@example.net"):
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.client.post(self.url() + "test/").status_code, 202)
            limited = self.client.post(self.url() + "test/")
            self.assertEqual(limited.status_code, 429)
            self.assertIn("1 per hour", limited.data["detail"])
        self.assertFalse(FailureAlertRateWindow.objects.filter(project=self.project).exists())
        enqueue.assert_called_once_with(str(self.project.pk), str(self.owner.pk))


if __name__ == "__main__":
    import unittest
    unittest.main()
