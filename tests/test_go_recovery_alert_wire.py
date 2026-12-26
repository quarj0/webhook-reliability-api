"""Paired fixture: real Go worker/DB/handler, Django outbox, local provider transports."""

import base64
import hashlib
import hmac
import json
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.test import APIClient

from apps.alerts.channels import seal_channel
from apps.alerts.fanout_worker import _authorize
from apps.alerts.models import (
    AlertChannelDelivery,
    FailureAlertOutbox,
    ProjectAlertChannel,
    ProjectAlertChannelMode,
    ProjectAlertPolicy,
    RecoveryAlertOutbox,
    RecoveryAlertPreference,
)
from apps.alerts.recovery_tasks import deliver_recovery_alerts, reconcile_recovery_alerts
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.webhooks.models import Account, Endpoint, Project

TOKEN = "whdr_" + "b" * 64
WEBHOOK_SECRET = "synthetic-fixture-webhook-secret-not-real"
Status = FailureAlertOutbox.Status


class GoRecoveryAlertWireTests(TestCase):
    def setUp(self):
        fixture = os.environ.get("HOOKSTRIDE_RECOVERY_WIRE_FIXTURE")
        if not fixture:
            self.skipTest("Paired Go wire fixture not supplied.")
        self.feed = json.loads(Path(fixture).read_text())
        self.owner = get_user_model().objects.create_user(
            username="recovery@example.net", email="recovery@example.net",
        )
        account = Account.objects.create(name="Recovery", slug="wire-recovery")
        self.project = Project.objects.create(
            id=self.feed["project"], account=account, name="Recovery", slug="wire",
        )
        self.endpoint = Endpoint.objects.create(
            id=self.feed["results"][0]["destination"], project=self.project,
            name="Fixture", url="https://receiver.example.net/wire",
        )
        self.subscription, _ = ProjectSubscription.objects.update_or_create(
            project=self.project, defaults={"provider": "direct", "plan_code": "team"},
        )
        AccountMembership.objects.create(
            account=account, user=self.owner, role=AccountMembership.Role.OWNER,
        )
        UserMFA.objects.create(
            user=self.owner, encrypted_secret="fixture", confirmed_at=timezone.now(),
        )
        _, token = ControlToken.issue(
            user=self.owner, name="Recovered destination fixture",
            expires_at=timezone.now()+timedelta(hours=1), mfa_verified=True,
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer "+token)
        self.url = f"/control/v1/projects/{self.project.pk}/recovery-alerts/"
        config = self.settings(
            GO_RECOVERY_ALERTS_ENABLED=True, GO_DASHBOARD_PROJECT_ID=str(self.project.pk),
            GO_DASHBOARD_READ_TOKEN=TOKEN, GO_DASHBOARD_ORIGIN="http://go-private.example.net",
            HOOKSTRIDE_FRONTEND_ORIGIN="https://dev.example.net",
            RESEND_API_KEY="synthetic-fixture-only", SUPPORT_EMAIL_FROM="notify@example.net",
            WEBHOOK_EGRESS_PROXY="http://fixture-egress.example.net",
            WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(bytes(32)).decode(),
        )
        config.enable()
        self.addCleanup(config.disable)

    def test_signed_fixture_respects_plan_opt_in_and_independent_channel_retry(self):
        self.assertEqual(self.client.get(self.url).json()["enabled"], False)
        connected = self.client.put(self.url, {"enabled": True}, format="json")
        self.assertEqual(connected.status_code, 200, connected.data)
        pref = RecoveryAlertPreference.objects.get(project=self.project)
        # The actual Go test emits its feed before pytest starts. Model the
        # existing explicit preference from before the recorded outage.
        first_observation = parse_datetime(self.feed["results"][0]["observed_at"])
        pref.enabled_at = first_observation - timedelta(seconds=1)
        pref.save(update_fields=["enabled_at"])
        ProjectAlertPolicy.objects.update_or_create(
            project=self.project, defaults={"included_per_hour": 3},
        )
        ProjectAlertChannelMode.objects.create(project=self.project)
        ProjectAlertChannel.objects.create(
            project=self.project, owner=self.owner, kind="email", enabled=True,
        )
        webhook = ProjectAlertChannel.objects.create(
            project=self.project, owner=self.owner, kind="webhook", enabled=True,
        )
        webhook.ciphertext = seal_channel(
            self.project.pk, webhook.revision, "https://alerts.example.net/wire", WEBHOOK_SECRET,
        )
        webhook.save(update_fields=["ciphertext"])
        ProjectAlertChannel.objects.create(
            project=self.project, owner=self.owner, kind="slack", enabled=False,
        )
        email = {}
        email_attempts = []
        wire = []
        got_cursors = []

        def private_feed(request):
            self.assertEqual(request.url.path, "/internal/v2/history/recovery-notices/")
            self.assertEqual(request.headers["Authorization"], "Bearer "+TOKEN)
            self.assertEqual(request.headers["X-Hookstride-Project"], str(self.project.pk))
            after = int(request.url.params["after"])
            got_cursors.append(after)
            return httpx.Response(
                200, headers={
                    "X-Hookstride-Data-Plane": "go", "X-Hookstride-Private-History-V2": "1",
                },
                json={**self.feed, "results": [
                    row for row in self.feed["results"] if row["sequence"] > after
                ]},
            )

        def local_email(url, *, headers, json, timeout):
            self.assertEqual(url, "https://api.resend.com/emails")
            self.assertEqual(json["to"], ["recovery@example.net"])
            key = headers["Idempotency-Key"]
            self.assertNotIn(key, email)
            email_attempts.append(key)
            if (json["subject"] == "Hookstride: a delivery recovered"
                    and email_attempts.count(key) == 1):
                return httpx.Response(
                    200, json={"id": "not-a-receipt"}, request=httpx.Request("POST", url),
                )
            email[key] = json["subject"]
            return httpx.Response(
                200, json={"id": str(uuid4())}, request=httpx.Request("POST", url),
            )

        def local_webhook(url, *, body, headers, proxy):
            self.assertEqual(url, "https://alerts.example.net/wire")
            stamp = headers["X-Hookstride-Timestamp"].encode()
            expected = hmac.new(WEBHOOK_SECRET.encode(), stamp + b"." + body, hashlib.sha256)
            self.assertEqual(headers["X-Hookstride-Signature"], "sha256="+expected.hexdigest())
            alert = json.loads(body)
            self.assertEqual(headers["X-Hookstride-Notification-ID"], alert["id"])
            self.assertNotIn("payload", alert)
            wire.append((alert["type"], alert["id"]))
            if alert["type"] == "delivery_recovered" and sum(
                kind == "delivery_recovered" for kind, _ in wire
            ) == 1:
                return 503
            return 204

        with (
            httpx.Client(transport=httpx.MockTransport(private_feed)) as feed_client,
            patch("apps.events.go_history._client", feed_client),
            patch("apps.alerts.recovery_tasks.httpx.post", side_effect=local_email),
            patch("apps.alerts.channels.post_notification", side_effect=local_webhook),
        ):
            reconcile_recovery_alerts()
            reconcile_recovery_alerts()
            deliver_recovery_alerts()
            recovery = RecoveryAlertOutbox.objects.get(kind="delivery_recovered")
            self.assertEqual(recovery.alertchanneldelivery_set.count(), 2)
            self.assertEqual(
                set(recovery.alertchanneldelivery_set.filter(status=Status.PENDING)
                    .values_list("channel_kind", flat=True)), {"email", "webhook"},
            )
            AlertChannelDelivery.objects.filter(
                recovery=recovery, status=Status.PENDING,
            ).update(next_attempt_at=timezone.now() - timedelta(seconds=1))
            deliver_recovery_alerts()
            deliver_recovery_alerts()
        self.assertEqual(got_cursors, [0, self.feed["high_water"]])
        recovery.refresh_from_db()
        self.assertEqual(recovery.status, Status.SENT)
        one_id = str(recovery.pk)
        self.assertEqual(
            [i for kind, i in wire if kind == "delivery_recovered"], [one_id, one_id],
        )
        self.assertEqual(email["hookstride-recovery-"+one_id], "Hookstride: a delivery recovered")
        self.assertEqual(email_attempts.count("hookstride-recovery-"+one_id), 2)
        self.assertEqual(
            dict(recovery.alertchanneldelivery_set.values_list("channel_kind", "attempts")),
            {"email": 2, "webhook": 2},
        )

    def test_no_read_or_send_when_off_and_downgrade_revokes_eligibility(self):
        with (
            patch("apps.events.go_history._client.stream") as read,
            patch("apps.alerts.recovery_tasks.httpx.post") as email,
            patch("apps.alerts.channels.post_notification") as webhook,
        ):
            reconcile_recovery_alerts()
            deliver_recovery_alerts()
            opted_in = self.client.put(self.url, {"enabled": True}, format="json")
            self.assertEqual(opted_in.status_code, 200)
            self.subscription.plan_code = "free"
            self.subscription.save(update_fields=["plan_code"])
            self.assertEqual(self.client.get(self.url).status_code, 404)
            reconcile_recovery_alerts()
            deliver_recovery_alerts()
            read.assert_not_called()
            email.assert_not_called()
            webhook.assert_not_called()
        self.assertFalse(RecoveryAlertOutbox.objects.exists())

    def test_expired_fanout_claim_cannot_send_before_reclaim(self):
        connected = self.client.put(self.url, {"enabled": True}, format="json")
        self.assertEqual(connected.status_code, 200, connected.data)
        first_observation = parse_datetime(self.feed["results"][0]["observed_at"])
        RecoveryAlertPreference.objects.filter(project=self.project).update(
            enabled_at=first_observation - timedelta(seconds=1),
        )
        ProjectAlertPolicy.objects.update_or_create(
            project=self.project, defaults={"included_per_hour": 3},
        )
        ProjectAlertChannelMode.objects.create(project=self.project)
        ProjectAlertChannel.objects.create(
            project=self.project, owner=self.owner, kind="email", enabled=True,
        )
        with patch("apps.alerts.recovery_tasks.go_history._read", return_value=self.feed):
            reconcile_recovery_alerts()
        recovery = RecoveryAlertOutbox.objects.get(kind="delivery_recovered")
        child = AlertChannelDelivery.objects.get(recovery=recovery, channel_kind="email")
        scoped_delivery_ids = []

        def expire_after_authorization(delivery, parent):
            channel = _authorize(delivery, parent)
            if delivery.pk == child.pk and delivery.lease_id is not None:
                scoped_delivery_ids.append(delivery.pk)
                AlertChannelDelivery.objects.filter(pk=delivery.pk).update(
                    lease_until=timezone.now() - timedelta(seconds=1),
                )
            return channel

        with patch("apps.alerts.recovery_tasks.send_recovery_email") as email:
            with patch(
                "apps.alerts.fanout_worker._authorize",
                side_effect=expire_after_authorization,
            ):
                deliver_recovery_alerts()
            self.assertEqual(scoped_delivery_ids, [child.pk])
            self.assertNotIn(recovery.pk, [c.args[0].pk for c in email.call_args_list])
            child.refresh_from_db()
            self.assertEqual((child.status, child.attempts), (Status.SENDING, 1))

            deliver_recovery_alerts()
            deliver_recovery_alerts()
            self.assertEqual(
                [c.args[0].pk for c in email.call_args_list].count(recovery.pk), 1,
            )
        child.refresh_from_db()
        self.assertEqual((child.status, child.attempts), (Status.SENT, 2))
