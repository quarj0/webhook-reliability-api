from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.alerts.models import (
    AlertChannelDelivery,
    FailureAlertOutbox,
    FailureAlertPreference,
    FailureAlertRateWindow,
    ProjectAlertChannel,
    ProjectAlertChannelMode,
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

    def test_go_generation_replay_does_not_reserve_or_rebroadcast_occurrence(self):
        # New fleet-wide authority, not a per-project rollout allowlist.
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        pref = self.enable()
        self.client.patch(self.url.replace("recovery-alerts/", "alerts/"),
                          {"alerts_per_hour": 5}, format="json")
        page = self.feed(
            {**self.row(1), "generation": 10},
            {**self.row(2), "generation": 10},
            {**self.row(3, "delivery_recovered"), "generation": 12},
        )
        with patch("apps.alerts.recovery_tasks.go_history._read", side_effect=[
            page, self.feed({**self.row(4), "generation": 10}),
        ]):
            reconcile_recovery_alerts()
            reconcile_recovery_alerts()
        pref.refresh_from_db()
        self.assertEqual(pref.last_sequence, 4)
        self.assertFalse(pref.history_gap)
        self.assertEqual(list(RecoveryAlertOutbox.objects.order_by("sequence").values_list(
            "sequence", "go_generation", "kind",
        )), [(1, 10, "circuit_opened"), (3, 12, "delivery_recovered")])
        self.assertEqual(FailureAlertRateWindow.objects.get(project=self.project).reserved_count, 2)
        with patch("apps.alerts.recovery_tasks.send_recovery_email") as send:
            deliver_recovery_alerts()
            deliver_recovery_alerts()
            self.assertEqual(send.call_count, 2)
        # A different transition at an already-bound generation is malformed.
        with patch("apps.alerts.recovery_tasks.go_history._read", return_value=self.feed(
            {**self.row(5, "delivery_recovered"), "generation": 10},
        )):
            reconcile_recovery_alerts()
        pref.refresh_from_db()
        self.assertEqual(pref.last_sequence, 4)
        self.assertEqual(RecoveryAlertOutbox.objects.count(), 2)

    def test_go_generation_database_fence_preserves_legacy_sequence_rows(self):
        fields = {
            "project": self.project, "owner": self.owner, "recipient_email": self.owner.email,
            "destination_id": self.endpoint.pk, "kind": "circuit_opened",
            "observed_at": timezone.now(),
        }
        RecoveryAlertOutbox.objects.create(sequence=1, go_generation=11, **fields)
        with self.assertRaises(IntegrityError), transaction.atomic():
            RecoveryAlertOutbox.objects.create(sequence=2, go_generation=11, **fields)
        with self.assertRaises(IntegrityError), transaction.atomic():
            RecoveryAlertOutbox.objects.create(sequence=2, go_generation=0, **fields)
        RecoveryAlertOutbox.objects.create(sequence=2, **fields)  # Old Go reader/producer.
        RecoveryAlertOutbox.objects.create(sequence=3, **fields)
        other = Endpoint.objects.create(
            project=self.project, name="Other", url="https://receiver.example.net/other",
        )
        RecoveryAlertOutbox.objects.create(sequence=4, go_generation=11, **{
            **fields, "destination_id": other.pk,
        })
        self.assertEqual(RecoveryAlertOutbox.objects.count(), 4)

    def test_malformed_or_foreign_page_does_not_move_cursor(self):
        pref = self.enable()
        for value in (
            {"project": "foreign", "results": [self.row(1)]},
            self.feed(self.row(1), self.row(1)),
            self.feed({**self.row(1), "kind": "unknown"}),
            self.feed({**self.row(1), "sequence": True}),
            self.feed({**self.row(1), "generation": True}),
            self.feed({**self.row(1), "generation": 0}),
            self.feed({**self.row(1), "generation": None}),
            self.feed({**self.row(1), "generation": 2**63}),
            self.feed({**self.row(1, "terminal_failure"), "generation": 1,
                       "event_id": str(uuid4())}),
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

    def test_go_http_issue_mutes_use_exact_owner_project_destination_and_budget(self):
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        preference = FailureAlertPreference.objects.create(
            project=self.project, owner=self.owner, enabled=True,
        )
        self.client.patch(self.url.replace("recovery-alerts/", "alerts/"),
                          {"alerts_per_hour": 5}, format="json")
        other_destination = Endpoint.objects.create(
            project=self.project, name="Other", url="https://receiver.example.net/other",
        )
        sibling = Project.objects.create(
            account=self.project.account, name="Sibling", slug="sibling",
        )
        foreign_destination = Endpoint.objects.create(
            project=sibling, name="Foreign", url="https://receiver.example.net/foreign",
        )
        def terminal(sequence, http_status, destination=None):
            return {**self.row(sequence, "terminal_failure"), "http_status": http_status,
                    "event_id": str(uuid4()), "destination": str(destination or self.endpoint.pk)}

        first, second = terminal(1, 503), terminal(2, 503)
        with self.settings(GO_TERMINAL_ALERTS_ENABLED=True):
            with patch("apps.alerts.recovery_tasks.go_history._read",
                       return_value=self.feed(first, second)):
                reconcile_go_terminal_failures()
            original = FailureAlertOutbox.objects.get(go_event_id=first["event_id"])
            self.assertIsNone(original.issue_http_status)  # Old Django reader compatible.
            self.assertEqual(original.go_issue_http_status, 503)
            self.assertEqual(original.go_destination_id, self.endpoint.pk)
            issue = f"/control/v2/projects/{self.project.pk}/alerts/issues/{original.pk}/"
            response = self.client.get(issue)
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["event_id"], first["event_id"])
            self.assertEqual(response.data["destination_id"], str(self.endpoint.pk))
            self.assertEqual(response.data["http_status"], 503)
            self.assertEqual(self.client.get(issue.replace(str(self.project.pk), str(sibling.pk)))
                             .status_code, 404)
            self.member.role = AccountMembership.Role.VIEWER
            self.member.save(update_fields=["role"])
            self.assertEqual(self.client.patch(issue, {"action": "ignore"}, format="json")
                             .status_code, 403)
            self.member.role = AccountMembership.Role.OWNER
            self.member.save(update_fields=["role"])
            self.assertEqual(self.client.patch(issue, {"action": "ignore"}, format="json")
                             .status_code, 200)
            self.assertEqual(FailureAlertOutbox.objects.filter(
                status=FailureAlertOutbox.Status.SUPPRESSED,
            ).count(), 2)
            muted = terminal(3, 503)
            distinct_code = terminal(4, 404)
            distinct_destination = terminal(5, 503, other_destination.pk)
            foreign = terminal(6, 503, foreign_destination.pk)
            with patch("apps.alerts.recovery_tasks.go_history._read", return_value=self.feed(
                muted, distinct_code, distinct_destination, foreign,
            )):
                reconcile_go_terminal_failures()
            self.assertEqual(FailureAlertOutbox.objects.get(go_event_id=muted["event_id"]).status,
                             FailureAlertOutbox.Status.SUPPRESSED)
            self.assertFalse(FailureAlertOutbox.objects.filter(go_event_id=foreign["event_id"]).exists())
            counter = FailureAlertRateWindow.objects.get(project=self.project)
            self.assertEqual(counter.reserved_count, 4)
            self.assertEqual(self.client.patch(issue, {"action": "unmute"}, format="json")
                             .status_code, 200)
            later = terminal(7, 503)
            with patch(
                "apps.alerts.recovery_tasks.go_history._read", return_value=self.feed(later),
            ):
                reconcile_go_terminal_failures()
            counter.refresh_from_db()
            self.assertEqual(counter.reserved_count, 5)
            with patch("apps.alerts.tasks._send_email") as send:
                deliver_failure_alerts()
                deliver_failure_alerts()
            self.assertEqual(send.call_count, 3)
            self.assertEqual(FailureAlertOutbox.objects.filter(
                status=FailureAlertOutbox.Status.SUPPRESSED,
            ).count(), 3)
        preference.refresh_from_db()
        self.assertEqual(preference.go_last_sequence, 7)

    def test_go_issue_mute_revokes_fanout_without_sending_or_replaying(self):
        FailureAlertPreference.objects.create(project=self.project, owner=self.owner, enabled=True)
        ProjectAlertChannelMode.objects.create(project=self.project)
        ProjectAlertChannel.objects.create(
            project=self.project, owner=self.owner, kind="email", enabled=True,
        )
        event = {**self.row(1, "terminal_failure"), "event_id": str(uuid4()), "http_status": 429}
        with self.settings(GO_TERMINAL_ALERTS_ENABLED=True):
            with patch(
                "apps.alerts.recovery_tasks.go_history._read", return_value=self.feed(event),
            ):
                reconcile_go_terminal_failures()
            parent = FailureAlertOutbox.objects.get(go_event_id=event["event_id"])
            child = AlertChannelDelivery.objects.get(failure=parent)
            issue = f"/control/v2/projects/{self.project.pk}/alerts/issues/{parent.pk}/"
            response = self.client.patch(issue, {"action": "snooze_1h"}, format="json")
            self.assertEqual(response.status_code, 200, response.data)
            with patch("apps.alerts.tasks._send_email") as send:
                deliver_failure_alerts()
                send.assert_not_called()
            child.refresh_from_db()
            self.assertEqual(child.status, FailureAlertOutbox.Status.SUPPRESSED)
            self.assertEqual(self.client.patch(issue, {"action": "unmute"}, format="json")
                             .status_code, 200)
            with patch("apps.alerts.tasks._send_email") as send:
                deliver_failure_alerts()
                send.assert_not_called()

    def test_terminal_failure_toggle_and_foreign_feed_fail_closed(self):
        preference = FailureAlertPreference.objects.create(
            project=self.project, owner=self.owner, enabled=True,
        )
        with (
            self.settings(GO_TERMINAL_ALERTS_ENABLED=False),
            patch("apps.alerts.recovery_tasks.go_history._read") as read,
        ):
            reconcile_go_terminal_failures()
            read.assert_not_called()
        for page in (
            {**self.feed(self.row(1)), "project": str(uuid4())},
            self.feed({**self.row(1, "terminal_failure"), "event_id": "invalid"}),
            self.feed({**self.row(1, "terminal_failure"), "event_id": str(uuid4()),
                       "http_status": True}),
            self.feed({**self.row(1, "terminal_failure"), "event_id": str(uuid4()),
                       "http_status": 200}),
            self.feed({**self.row(1), "http_status": 503}),
        ):
            with (
                self.settings(GO_TERMINAL_ALERTS_ENABLED=True),
                patch("apps.alerts.recovery_tasks.go_history._read", return_value=page),
            ):
                reconcile_go_terminal_failures()
            preference.refresh_from_db()
            self.assertEqual(preference.go_last_sequence, 0)
            self.assertFalse(FailureAlertOutbox.objects.exists())


@pytest.mark.django_db(transaction=True)
def test_periodic_alert_scans_survive_source_session_recycling(settings):
    settings.GO_RECOVERY_ALERTS_ENABLED = True
    settings.GO_TERMINAL_ALERTS_ENABLED = True
    module = "apps.alerts.recovery_tasks"
    owner = get_user_model().objects.create_user(username="pool-alerts", email="pool@example.net")
    projects = []
    for index in range(6):
        account = Account.objects.create(name=f"Pool alert {index}", slug=f"pool-alert-{index}",
                                         is_active=index != 4)
        project = Project.objects.create(account=account, name="Production", slug="prod",
                                         is_active=index != 5)
        projects.append(project)
        for model in (RecoveryAlertPreference, FailureAlertPreference):
            model.objects.create(project=project, owner=owner, enabled=index != 3)
    seen = []

    def visit(preference_or_id):
        seen.append(getattr(preference_or_id, "project_id", preference_or_id))
        if connection.vendor == "postgresql":
            connection.close()

    expected = [project.pk for project in projects[:3]]
    with (
        patch(f"{module}.PREFERENCE_BATCH_SIZE", 2),
        patch.object(connection, "chunked_cursor", side_effect=AssertionError("named cursor")),
        patch(f"{module}.reconcile_preference", side_effect=visit),
        patch(f"{module}.reconcile_terminal_preference", side_effect=visit),
        patch(f"{module}.go_history.uses_go_history", return_value=True),
        patch(f"{module}._deliver_project_recovery_alerts", side_effect=visit),
    ):
        for task in (
            reconcile_recovery_alerts, reconcile_go_terminal_failures, deliver_recovery_alerts,
        ):
            task()
            assert seen == expected
            seen.clear()
