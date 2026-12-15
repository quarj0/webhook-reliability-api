from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.alerts.models import (
    FailureAlertOutbox,
    FailureAlertPreference,
    FailureAlertRateWindow,
    RecoveryAlertOutbox,
    RecoveryAlertPreference,
)
from apps.alerts.recovery_tasks import (
    deliver_recovery_alerts,
    reconcile_go_terminal_failures,
    reconcile_recovery_alerts,
    safe_recovery_message,
)
from apps.alerts.tasks import MAX_PER_PROJECT_HOUR, _safe_message, deliver_failure_alerts
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.events.go_history import GoHistoryUnavailable
from apps.webhooks.models import Account, Endpoint, Project


class RecoveryAlertTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(
            username="recovery@example.net", email="recovery@example.net",
        )
        account = Account.objects.create(name="Recovery", slug="recovery-alerts")
        self.project = Project.objects.create(account=account, name="Recovery", slug="pilot")
        ProjectSubscription.objects.update_or_create(
            project=self.project, defaults={"provider": "direct", "plan_code": "team"},
        )
        self.member = AccountMembership.objects.create(
            account=account, user=self.owner, role=AccountMembership.Role.OWNER,
        )
        UserMFA.objects.create(
            user=self.owner, encrypted_secret="fixture", confirmed_at=timezone.now(),
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Recovery", url="https://receiver.example.net/private",
        )
        self.client = APIClient()
        _, token = ControlToken.issue(
            user=self.owner, name="Recovery fixture", expires_at=timezone.now()+timedelta(hours=1),
            mfa_verified=True,
        )
        self.client.credentials(HTTP_AUTHORIZATION="Bearer "+token)
        self.url = f"/control/v1/projects/{self.project.pk}/recovery-alerts/"
        self.config = self.settings(
            GO_RECOVERY_ALERTS_ENABLED=True,
            GO_DASHBOARD_PROJECT_ID=str(self.project.pk),
            HOOKSTRIDE_FRONTEND_ORIGIN="https://dev.example.net",
        )
        self.config.enable()
        self.addCleanup(self.config.disable)

    def enable(self):
        response = self.client.put(self.url, {"enabled": True}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        return RecoveryAlertPreference.objects.get(project=self.project)

    def row(self, sequence, kind="circuit_opened", when=None):
        return {
            "sequence": sequence,
            "destination": str(self.endpoint.pk),
            "kind": kind,
            "observed_at": (when or timezone.now()).isoformat(),
        }

    def feed(self, *rows, high_water=None):
        if high_water is None:
            high_water = max((row["sequence"] for row in rows), default=0)
        return {
            "project": str(self.project.pk),
            "results": list(rows),
            "high_water": high_water,
        }

    def test_disabled_and_owner_only(self):
        with self.settings(GO_RECOVERY_ALERTS_ENABLED=False):
            self.assertEqual(self.client.get(self.url).status_code, 404)
        with patch("apps.alerts.recovery_tasks.go_history._read") as read:
            reconcile_recovery_alerts()
            read.assert_not_called()
        self.assertEqual(
            self.client.put(self.url, {"enabled": "true"}, format="json").status_code, 400,
        )
        self.member.role = AccountMembership.Role.VIEWER
        self.member.save(update_fields=["role"])
        self.assertEqual(
            self.client.put(self.url, {"enabled": True}, format="json").status_code, 403,
        )

    def test_cursor_outbox_opt_in_and_distinct_recovery_semantics(self):
        pref = self.enable()
        self.client.patch(self.url.replace('recovery-alerts/', 'alerts/'),
                          {"alerts_per_hour": 2}, format="json")
        page = self.feed(
            self.row(1, when=pref.enabled_at-timedelta(seconds=1)),
            self.row(2),
            self.row(3, "circuit_closed"),
            self.row(4, "delivery_recovered"),
        )
        with patch(
            "apps.alerts.recovery_tasks.go_history._read",
            side_effect=[page, self.feed(high_water=4)],
        ):
            reconcile_recovery_alerts()
            reconcile_recovery_alerts()
        pref.refresh_from_db()
        self.assertEqual(pref.last_sequence, 4)
        self.assertFalse(pref.history_gap)
        self.assertEqual(
            list(RecoveryAlertOutbox.objects.order_by("sequence").values_list(
                "sequence", flat=True,
            )),
            [2, 4],
        )
        with patch("apps.alerts.recovery_tasks.send_recovery_email") as send:
            deliver_recovery_alerts()
            deliver_recovery_alerts()
            self.assertEqual(send.call_count, 2)
        self.assertEqual(
            RecoveryAlertOutbox.objects.filter(status=FailureAlertOutbox.Status.SENT).count(),
            2,
        )
        msg = str(safe_recovery_message(RecoveryAlertOutbox.objects.get(sequence=4)))
        self.assertIn("does not mean the entire backlog has drained", msg)
        self.assertNotIn(self.endpoint.url, msg)
        self.assertNotIn(self.endpoint.signing_secret, msg)

    def test_malformed_or_foreign_page_does_not_move_cursor(self):
        pref = self.enable()
        for value in (
            {"project": "foreign", "results": [self.row(1)]},
            self.feed(self.row(1), self.row(1)),
            self.feed({**self.row(1), "kind": "unknown"}),
            self.feed({**self.row(1), "sequence": True}),
        ):
            with patch(
                "apps.alerts.recovery_tasks.go_history._read",
                return_value=value,
            ):
                reconcile_recovery_alerts()
            pref.refresh_from_db()
            self.assertEqual(pref.last_sequence, 0)
            self.assertFalse(RecoveryAlertOutbox.objects.exists())

    def test_shared_limit_gap_and_revoked_owner(self):
        pref = self.enable()
        self.client.patch(self.url.replace('recovery-alerts/', 'alerts/'),
                          {"alerts_per_hour": MAX_PER_PROJECT_HOUR}, format="json")
        FailureAlertRateWindow.objects.create(
            project=self.project,
            window_start=timezone.now().replace(minute=0, second=0, microsecond=0),
            reserved_count=MAX_PER_PROJECT_HOUR-1,
        )
        with patch(
            "apps.alerts.recovery_tasks.go_history._read",
            return_value=self.feed(self.row(2), self.row(3)),
        ):
            reconcile_recovery_alerts()
        pref.refresh_from_db()
        self.assertTrue(pref.history_gap)
        self.assertEqual(pref.last_sequence, 3)
        self.assertEqual(
            RecoveryAlertOutbox.objects.filter(status=FailureAlertOutbox.Status.PENDING).count(),
            1,
        )
        self.assertEqual(
            RecoveryAlertOutbox.objects.filter(status=FailureAlertOutbox.Status.SUPPRESSED).count(),
            1,
        )
        self.member.role = AccountMembership.Role.VIEWER
        self.member.save(update_fields=["role"])
        with patch("apps.alerts.recovery_tasks.send_recovery_email") as send:
            deliver_recovery_alerts()
            send.assert_not_called()
        self.assertEqual(
            RecoveryAlertOutbox.objects.filter(status=FailureAlertOutbox.Status.SUPPRESSED).count(),
            2,
        )

    def test_opt_out_suppresses_and_paused_destination_is_not_notified(self):
        self.enable()
        with patch(
            "apps.alerts.recovery_tasks.go_history._read",
            return_value=self.feed(self.row(1)),
        ):
            reconcile_recovery_alerts()
        self.assertEqual(
            self.client.put(self.url, {"enabled": False}, format="json").status_code, 200,
        )
        self.assertEqual(
            RecoveryAlertOutbox.objects.get(sequence=1).status,
            FailureAlertOutbox.Status.SUPPRESSED,
        )
        self.enable()
        self.endpoint.is_active = False
        self.endpoint.save(update_fields=["is_active"])
        with patch(
            "apps.alerts.recovery_tasks.go_history._read",
            return_value=self.feed(self.row(2)),
        ):
            reconcile_recovery_alerts()
        self.assertEqual(RecoveryAlertOutbox.objects.count(), 1)
        self.assertEqual(RecoveryAlertPreference.objects.get(project=self.project).last_sequence, 2)

    def test_expired_empty_feed_reports_gap_and_advances_cursor(self):
        pref = self.enable()
        with patch(
            "apps.alerts.recovery_tasks.go_history._read",
            return_value=self.feed(high_water=12),
        ):
            reconcile_recovery_alerts()
        pref.refresh_from_db()
        self.assertEqual(pref.last_sequence, 12)
        self.assertTrue(pref.history_gap)
        self.assertFalse(RecoveryAlertOutbox.objects.exists())
        with patch(
            "apps.alerts.recovery_tasks.go_history._read",
            return_value=self.feed(high_water=3),
        ):
            reconcile_recovery_alerts()
        pref.refresh_from_db()
        self.assertEqual(pref.last_sequence, 12)

    def test_terminal_failure_uses_existing_owner_outbox(self):
        self.enable()
        terminal = FailureAlertPreference.objects.create(
            project=self.project, owner=self.owner, enabled=True,
        )
        event_id = uuid4()
        page = self.feed(
            {**self.row(1, "terminal_failure", terminal.updated_at - timedelta(seconds=1)),
             "event_id": str(uuid4())},
            self.row(2, "delivery_recovered"),
            {**self.row(3, "terminal_failure"), "event_id": str(event_id)},
            {**self.row(4, "terminal_failure"), "event_id": str(event_id)},
        )
        with (
            self.settings(GO_TERMINAL_ALERTS_ENABLED=True),
            patch(
                "apps.alerts.recovery_tasks.go_history._read",
                side_effect=[page, self.feed(high_water=4), page],
            ),
            patch("apps.alerts.tasks._send_email") as send,
        ):
            reconcile_go_terminal_failures()
            reconcile_go_terminal_failures()
            reconcile_recovery_alerts()
            deliver_failure_alerts()
            deliver_failure_alerts()
            send.assert_called_once()
        terminal.refresh_from_db()
        self.assertEqual(terminal.go_last_sequence, 4)
        outbox = FailureAlertOutbox.objects.get()
        self.assertEqual(outbox.go_event_id, event_id)
        self.assertEqual(outbox.status, FailureAlertOutbox.Status.SENT)
        message = _safe_message(outbox)
        self.assertIn(str(event_id), message["text"])
        self.assertNotIn(self.endpoint.url, message["text"])
        self.assertEqual(RecoveryAlertOutbox.objects.get().sequence, 2)

    def test_terminal_failure_toggle_and_foreign_feed_fail_closed(self):
        preference = FailureAlertPreference.objects.create(
            project=self.project, owner=self.owner, enabled=True,
        )
        with patch("apps.alerts.recovery_tasks.go_history._read") as read:
            reconcile_go_terminal_failures()
            read.assert_not_called()
        for page in (
            {**self.feed(self.row(1)), "project": str(uuid4())},
            self.feed({**self.row(1, "terminal_failure"), "event_id": "invalid"}),
        ):
            with (
                self.settings(GO_TERMINAL_ALERTS_ENABLED=True),
                patch("apps.alerts.recovery_tasks.go_history._read", return_value=page),
            ):
                reconcile_go_terminal_failures()
            preference.refresh_from_db()
            self.assertEqual(preference.go_last_sequence, 0)
            self.assertFalse(FailureAlertOutbox.objects.exists())

    def test_fleet_alerts_discover_multiple_projects_without_a_pilot(self):
        first = self.project
        # Persist two independently owned Go-fenced projects and one unfenced project.
        first.django_admission_epoch = uuid4()
        first.save(update_fields=["django_admission_epoch"])
        second_account = Account.objects.create(name="Second", slug="second-alerts")
        second = Project.objects.create(
            account=second_account, name="Second", slug="second", django_admission_epoch=uuid4(),
        )
        third = Project.objects.create(account=second_account, name="Third", slug="third")
        second_owner = get_user_model().objects.create_user(
            username="second@example.net", email="second@example.net",
        )
        AccountMembership.objects.create(
            account=second_account, user=second_owner, role=AccountMembership.Role.OWNER,
        )
        endpoints = {first.pk: self.endpoint}
        for project, owner in ((first, self.owner), (second, second_owner), (third, second_owner)):
            ProjectSubscription.objects.update_or_create(
                project=project, defaults={"provider": "direct", "plan_code": "team"},
            )
            RecoveryAlertPreference.objects.create(
                project=project, owner=owner, enabled=True, enabled_at=timezone.now(),
            )
            FailureAlertPreference.objects.create(project=project, owner=owner, enabled=True)
            if project.pk != first.pk:
                endpoints[project.pk] = Endpoint.objects.create(
                    project=project, name="Receiver", url="https://receiver.example.net",
                )

        def feed(project, *_args, **_kwargs):
            if project.pk == first.pk:
                raise GoHistoryUnavailable
            return {
                "project": str(project.pk), "high_water": 2,
                "results": [
                    {**self.row(1), "destination": str(endpoints[project.pk].pk)},
                    {
                        **self.row(2, "terminal_failure"),
                        "destination": str(endpoints[project.pk].pk),
                        "event_id": str(uuid4()),
                    },
                ],
            }

        with (
            self.settings(GO_DASHBOARD_PROJECT_ID="", GO_TERMINAL_ALERTS_ENABLED=True),
            patch("apps.alerts.recovery_tasks.go_history._read", side_effect=feed) as read,
        ):
            reconcile_recovery_alerts()
            reconcile_go_terminal_failures()
            self.assertEqual(
                {call.args[0].pk for call in read.call_args_list}, {first.pk, second.pk},
            )
            self.assertEqual(read.call_count, 4)
            self.assertEqual(
                RecoveryAlertOutbox.objects.get().project_id, second.pk,
            )
            self.assertEqual(FailureAlertOutbox.objects.get().project_id, second.pk)
            with patch("apps.alerts.recovery_tasks.send_recovery_email") as send:
                deliver_recovery_alerts()
                send.assert_called_once()
                self.assertEqual(send.call_args.args[0].recipient_email, second_owner.email)
        self.assertEqual(RecoveryAlertPreference.objects.get(project=first).last_sequence, 0)
        self.assertEqual(RecoveryAlertPreference.objects.get(project=third).last_sequence, 0)
