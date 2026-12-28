from datetime import timedelta
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.alerts.models import (
    FailureAlertIssueMute,
    FailureAlertOutbox,
    FailureAlertPreference,
    FailureAlertRateWindow,
    ProjectAlertPolicy,
)
from apps.alerts.tasks import _safe_message, deliver_failure_alerts, queue_failure
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project
from apps.webhooks.tasks import deliver_event


class AlertIssueActionsTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(
            username="issue-owner@example.net", email="issue-owner@example.net",
        )
        self.viewer = user_model.objects.create_user(
            username="issue-viewer@example.net", email="issue-viewer@example.net",
        )
        account = Account.objects.create(name="Issue test", slug="issue-test")
        self.project = Project.objects.create(account=account, name="QA", slug="qa")
        ProjectSubscription.objects.update_or_create(
            project=self.project, defaults={"provider": "direct", "plan_code": "team"},
        )
        self.sibling = Project.objects.create(account=account, name="Other", slug="other")
        self.first = Endpoint.objects.create(
            project=self.project, name="One", url="https://one.example.net/",
        )
        self.second = Endpoint.objects.create(
            project=self.project, name="Two", url="https://two.example.net/",
        )
        for user, role in (
            (self.owner, AccountMembership.Role.OWNER),
            (self.viewer, AccountMembership.Role.VIEWER),
        ):
            AccountMembership.objects.create(account=account, user=user, role=role)
            UserMFA.objects.create(
                user=user, encrypted_secret="test-only", confirmed_at=timezone.now(),
            )
        FailureAlertPreference.objects.create(project=self.project, owner=self.owner, enabled=True)
        ProjectAlertPolicy.objects.create(project=self.project, included_per_hour=5)
        self.client = APIClient()
        self.authenticate(self.owner)

    def authenticate(self, user):
        _, raw = ControlToken.issue(
            user=user, name="Tests", expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)

    def failure(self, code, destination=None):
        event = Event.objects.create(
            endpoint=destination or self.first, event_type="test.failure",
            payload={"private_marker": "not-for-notifications"}, status=Event.Status.FAILED,
            terminal_http_failure_status=code,
        )
        DeliveryAttempt.objects.create(event=event, attempt_number=1, status_code=code)
        self.assertTrue(queue_failure(event.pk))
        return FailureAlertOutbox.objects.get(event=event)

    def url(self, notice, project=None):
        return f"/control/v1/projects/{(project or self.project).pk}/alerts/issues/{notice.pk}/"

    def action(self, notice, action):
        result = self.client.patch(self.url(notice), {"action": action}, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        return result

    def test_ignore_is_exact_cancels_pending_and_uses_no_new_quota(self):
        notice = self.failure(503)
        self.assertIn(f"?issue={notice.pk}", _safe_message(notice)["text"])
        self.assertNotIn("not-for-notifications", _safe_message(notice)["text"])
        response = self.client.get(self.url(notice))
        self.assertEqual(response.data["state"], "active")
        self.assertFalse(FailureAlertIssueMute.objects.exists())
        self.assertEqual(self.action(notice, "ignore").data["state"], "ignored")
        notice.refresh_from_db()
        self.assertEqual(notice.status, FailureAlertOutbox.Status.SUPPRESSED)
        with patch("apps.alerts.fanout_worker.reserve_paid_notification") as paid:
            self.assertEqual(self.failure(503).status, FailureAlertOutbox.Status.SUPPRESSED)
            paid.assert_not_called()
        self.assertEqual(FailureAlertRateWindow.objects.get(project=self.project).reserved_count, 1)
        self.assertEqual(self.failure(403).status, FailureAlertOutbox.Status.PENDING)
        self.assertEqual(self.failure(503, self.second).status, FailureAlertOutbox.Status.PENDING)
        self.assertEqual(self.action(notice, "unmute").data["state"], "active")
        self.assertEqual(self.failure(503).status, FailureAlertOutbox.Status.PENDING)

    def test_snooze_expires_and_unclassified_failure_has_no_action(self):
        notice = self.failure(503)
        data = self.action(notice, "snooze_1h").data
        self.assertEqual(data["state"], "snoozed")
        self.assertIsNotNone(data["snoozed_until"])
        unknown = self.failure(None)
        self.assertEqual(unknown.status, FailureAlertOutbox.Status.PENDING)
        self.assertNotIn("?issue=", _safe_message(unknown)["text"])
        self.assertEqual(self.client.get(self.url(unknown)).status_code, 404)
        FailureAlertIssueMute.objects.update(snoozed_until=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client.get(self.url(notice)).data["state"], "active")
        self.assertEqual(self.failure(503).status, FailureAlertOutbox.Status.PENDING)

    @override_settings(WEBHOOK_MAX_ATTEMPTS=1)
    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.stream_delivery")
    def test_terminal_http_response_is_muted_with_matching_issue(self, stream, validate):
        self.action(self.failure(503), "ignore")
        event = Event.objects.create(
            endpoint=self.first, event_type="test.failure", payload={},
        )
        response = Mock(status_code=503, headers={})
        response.iter_bytes.return_value = [b""]
        stream.return_value.__enter__.return_value = response
        deliver_event.run(str(event.pk))
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.FAILED)
        self.assertEqual(event.terminal_http_failure_status, 503)
        self.assertTrue(queue_failure(event.pk))
        notice = FailureAlertOutbox.objects.get(event=event)
        self.assertEqual(notice.issue_http_status, 503)
        self.assertEqual(notice.status, FailureAlertOutbox.Status.SUPPRESSED)

    def test_preflight_failure_after_503_is_not_muted(self):
        self.action(self.failure(503), "ignore")
        event = Event.objects.create(
            endpoint=self.first, event_type="test.failure", payload={},
            status=Event.Status.PENDING, attempt_count=1,
        )
        DeliveryAttempt.objects.create(event=event, attempt_number=1, status_code=503)
        self.first.is_active = False
        self.first.save(update_fields=["is_active"])
        deliver_event.run(str(event.pk))
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.FAILED)
        self.assertIsNone(event.terminal_http_failure_status)
        self.assertEqual(event.attempt_count, 1)
        self.assertTrue(queue_failure(event.pk))
        notice = FailureAlertOutbox.objects.get(event=event)
        self.assertIsNone(notice.issue_http_status)
        self.assertEqual(notice.status, FailureAlertOutbox.Status.PENDING)

    def test_nonowner_and_sibling_project_cannot_change_issue(self):
        notice = self.failure(503)
        self.assertEqual(self.client.patch(
            self.url(notice, self.sibling), {"action": "ignore"}, format="json",
        ).status_code, 404)
        self.authenticate(self.viewer)
        self.assertEqual(self.client.patch(
            self.url(notice), {"action": "ignore"}, format="json",
        ).status_code, 403)
        self.assertFalse(FailureAlertIssueMute.objects.exists())

    def test_muted_issue_can_be_unmuted_after_alert_retention(self):
        notice = self.failure(503)
        self.action(notice, "ignore")
        notice.event.delete()
        base = f"/control/v1/projects/{self.project.pk}/alerts/issues/mutes/"
        response = self.client.get(base)
        rule = response.data["results"][0]
        self.assertEqual(rule["state"], "ignored")
        self.assertEqual(rule["http_status"], 503)
        self.assertEqual(self.client.delete(f"{base}{rule['id']}/").status_code, 204)
        self.assertFalse(FailureAlertIssueMute.objects.exists())
        self.assertEqual(self.failure(503).status, FailureAlertOutbox.Status.PENDING)

    @patch("apps.alerts.tasks._send_email")
    def test_worker_rechecks_mute_or_pause_after_claim(self, send):
        original = FailureAlertOutbox.save
        for action in ("mute", "pause"):
            with self.subTest(action=action):
                notice = self.failure(503)

                def claim_then_change(row, *args, action=action, **kwargs):
                    original(row, *args, **kwargs)
                    if row.status == FailureAlertOutbox.Status.SENDING:
                        if action == "mute":
                            FailureAlertIssueMute.objects.create(
                                project=self.project, destination=self.first,
                                http_status=503, ignored=True,
                            )
                        else:
                            FailureAlertPreference.objects.filter(project=self.project).update(
                                enabled=False,
                            )

                with patch.object(FailureAlertOutbox, "save", claim_then_change):
                    deliver_failure_alerts()
                send.assert_not_called()
                notice.refresh_from_db()
                self.assertEqual(notice.status, FailureAlertOutbox.Status.SUPPRESSED)
                FailureAlertIssueMute.objects.filter(project=self.project).delete()
                FailureAlertPreference.objects.filter(project=self.project).update(enabled=True)

    @patch("apps.alerts.tasks._send_email")
    def test_worker_rechecks_mute_before_send(self, send):
        notice = self.failure(503)
        FailureAlertIssueMute.objects.create(
            project=self.project, destination=self.first, http_status=503, ignored=True,
        )
        deliver_failure_alerts()
        notice.refresh_from_db()
        self.assertEqual(notice.status, FailureAlertOutbox.Status.SUPPRESSED)
        send.assert_not_called()
