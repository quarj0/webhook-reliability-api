"""Preview security, verified ingress, bounded delivery, and production isolation."""

import hashlib
import hmac
import json
import time
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.controlplane.models import AccountMembership, ControlToken
from apps.ingress.models import (
    EventRoute,
    IncomingSource,
    LocalForwardingDelivery,
    LocalForwardingSession,
)
from apps.ingress.tasks import prune_local_forwarding_sessions
from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project, UsageMonthly


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_LOCAL_FORWARDING_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
)
class LocalForwardingTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="local@example.com")
        self.account = Account.objects.create(name="Local", slug="local")
        self.project = Project.objects.create(
            account=self.account, name="Test", slug="test", monthly_event_quota=10000
        )
        self.member = AccountMembership.objects.create(
            account=self.account, user=self.user, role="developer"
        )
        self.token, self.raw_token = ControlToken.issue(
            user=self.user, name="Test", expires_at=timezone.now() + timedelta(hours=2)
        )
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + self.raw_token)
        self.source = IncomingSource.objects.create(
            project=self.project, name="Test", provider="custom", signing_secret="source-secret"
        )
        self.base = f"/control/v1/projects/{self.project.pk}/local-sessions/"

    def create(self, **body):
        return self.client.post(
            self.base, {"source_id": str(self.source.pk), **body}, format="json"
        )

    def start(self):
        response = self.create()
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["id"]

    def post(self, session, suffix, **data):
        return self.client.post(f"{self.base}{session}/{suffix}/", data, format="json")

    def poll(self, session):
        return self.post(session, "poll", wait_seconds=0)

    def ingest(self, number=1, *, valid=True, extra="", source=None):
        source = source or self.source
        raw = json.dumps({"id": str(number), "type": "test.created", "data": extra}).encode()
        timestamp = str(int(time.time()))
        signature = hmac.new(
            source.get_signing_secret().encode(), timestamp.encode() + b"." + raw, hashlib.sha256
        ).hexdigest()
        return self.client.post(
            f"/ingest/v1/{source.pk}/",
            raw,
            content_type="application/json",
            HTTP_X_WEBHOOK_TIMESTAMP=timestamp,
            HTTP_X_WEBHOOK_SIGNATURE="sha256=" + (signature if valid else "invalid"),
        )

    def test_success_only_new_verified_events_and_idempotent_ack(self):
        self.assertEqual(self.ingest(0).status_code, 200)
        session = self.start()
        self.assertEqual(self.poll(session).data, {"events": []})
        self.assertEqual(self.ingest(1).status_code, 200)
        result = self.poll(session)
        self.assertEqual(result["Cache-Control"], "no-store")
        event = result.data["events"][0]
        self.assertEqual(event["attempt"], 1)
        self.assertEqual(event["event"]["source_id"], str(self.source.pk))
        self.assertNotIn("signature", json.dumps(result.data))
        event_id = event["event"]["id"]
        for _ in range(2):
            self.assertEqual(self.post(session, f"events/{event_id}/ack").status_code, 200)
        self.assertEqual(self.poll(session).data, {"events": []})
        self.assertEqual(self.ingest(0).status_code, 200)  # old replay never reaches preview
        self.assertEqual(LocalForwardingDelivery.objects.count(), 1)

    @override_settings(
        GO_DASHBOARD_ORIGIN="http://private.example.test",
        GO_DASHBOARD_READ_TOKEN="whdr_" + "a" * 64,
        SECRET_KEY="test-only-local-preview-" * 4,
    )
    def test_signed_go_preview_rejects_cross_source_event(self):
        import base64

        import httpx

        from apps.destinations.studio_trust import studio_signer

        type(self.project).objects.filter(pk=self.project.pk).update(
            django_admission_epoch=uuid.uuid4()
        )
        IncomingSource.objects.filter(pk=self.source.pk).update(go_managed=True)

        def handle(request):
            self.assertEqual(request.url.path, "/internal/v2/local-preview/")
            signature = base64.urlsafe_b64decode(request.headers["X-Preview-Signature"] + "==")
            studio_signer()[1].public_key().verify(
                signature, b"hookstride:local-preview:v1\x00" + request.content
            )
            command = json.loads(request.content)
            self.assertEqual(command["project"], str(self.project.pk))
            self.assertEqual(command["source"], str(self.source.pk))
            data = {"started": True}
            if command["action"] == "poll":
                data = {"events": [{"event": {
                    "id": str(uuid.uuid4()), "source_id": str(uuid.uuid4()),
                    "received_at": timezone.now().isoformat(), "type": "test",
                    "data": {"other": "never-return-this"},
                }, "attempt": 1}]}
            return httpx.Response(200, json=data, headers={"X-Hookstride-Data-Plane": "go"})

        with httpx.Client(transport=httpx.MockTransport(handle)) as client, patch(
            "apps.ingress.go_preview._client", client
        ):
            response = self.poll(self.start())
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("never-return-this", str(response.data))

    @patch("apps.ingress.forwarding_api.preview_command")
    def test_go_preview_uses_bound_session_and_ends_on_transport_change(self, command):
        type(self.project).objects.filter(pk=self.project.pk).update(
            django_admission_epoch=uuid.uuid4()
        )
        IncomingSource.objects.filter(pk=self.source.pk).update(go_managed=True)
        session = self.start()
        self.assertEqual(command.call_args.args[2], "start")
        self.assertEqual(self.client.get(self.base).data["sessions"][0]["id"], session)
        command.return_value = {"events": []}
        self.assertEqual(self.poll(session).data, {"events": []})
        self.assertEqual(command.call_args.args[2], "poll")
        command.return_value = {"acknowledged": True}
        self.assertEqual(self.post(session, f"events/{uuid.uuid4()}/ack").status_code, 200)
        self.assertEqual(command.call_args.args[2], "ack")
        IncomingSource.objects.filter(pk=self.source.pk).update(go_managed=False)
        self.assertEqual(self.poll(session).status_code, 404)
        self.assertEqual(self.post(session, "revoke").status_code, 200)
        self.assertEqual(command.call_args.args[2], "revoke")

    def test_existing_session_cannot_read_after_source_moves_to_go(self):
        session = self.start()
        self.assertEqual(self.ingest().status_code, 200)
        delivery = LocalForwardingDelivery.objects.get(session_id=session)
        IncomingSource.objects.filter(pk=self.source.pk).update(go_managed=True)
        self.assertEqual(self.poll(session).status_code, 404)
        self.assertEqual(
            self.post(session, f"events/{delivery.message_id}/ack").status_code, 404,
        )
        self.assertEqual(self.client.get(self.base).data["sessions"], [])
        self.assertEqual(self.create().status_code, 404)
        # Authorized creator can still terminate the now-unavailable session.
        self.assertEqual(self.post(session, "revoke").status_code, 200)
        delivery.refresh_from_db()
        self.assertIsNone(delivery.acknowledged_at)

    def test_invalid_signature_never_enters_queue(self):
        session = self.start()
        self.assertEqual(self.ingest(valid=False).status_code, 401)
        self.assertEqual(self.poll(session).data["events"], [])
        self.assertFalse(UsageMonthly.objects.exists())

    def test_provider_duplicate_never_creates_second_local_delivery(self):
        self.start()
        self.ingest()
        self.ingest()
        self.assertEqual(LocalForwardingDelivery.objects.count(), 1)
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)

    def test_reconnect_reoffers_unacknowledged_stable_id(self):
        session = self.start()
        self.ingest()
        first = self.poll(session).data["events"][0]
        self.assertEqual(self.poll(session).data["events"], [])  # lease prevents hot retries
        LocalForwardingDelivery.objects.update(available_at=timezone.now() - timedelta(seconds=1))
        second = self.poll(session).data["events"][0]
        self.assertEqual(second["event"], first["event"])
        self.assertEqual(second["attempt"], 2)

    def test_session_revocation_stops_poll_and_ack(self):
        session = self.start()
        self.ingest()
        event = self.poll(session).data["events"][0]["event"]["id"]
        self.assertEqual(self.post(session, "revoke").status_code, 200)
        self.assertEqual(self.poll(session).status_code, 410)
        self.assertEqual(self.post(session, f"events/{event}/ack").status_code, 410)
        self.assertEqual(self.post(session, "revoke").status_code, 200)

    def test_revoked_or_expired_control_token_stops_existing_session(self):
        session = self.start()
        self.token.revoke()
        self.assertEqual(self.poll(session).status_code, 401)
        self.token.revoked_at = None
        self.token.is_active = True
        self.token.expires_at = timezone.now() - timedelta(seconds=1)
        self.token.save()
        self.assertEqual(self.poll(session).status_code, 401)

    def test_invalid_or_delivery_credentials_rejected(self):
        _, delivery_key = APIKey.issue(project=self.project, name="delivery")
        for token in ["invalid", delivery_key]:
            self.client.credentials(HTTP_AUTHORIZATION="Bearer " + token)
            self.assertEqual(self.create().status_code, 401)

    def test_session_is_bound_to_creating_token(self):
        session = self.start()
        _, other = ControlToken.issue(
            user=self.user, name="Second", expires_at=timezone.now() + timedelta(hours=1)
        )
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + other)
        self.assertEqual(self.poll(session).status_code, 404)
        self.assertEqual(self.post(session, "revoke").status_code, 404)

    def test_cross_tenant_source_session_and_ack_denied(self):
        session = self.start()
        self.ingest()
        event_id = self.poll(session).data["events"][0]["event"]["id"]
        account = Account.objects.create(name="Outside", slug="outside-local")
        project = Project.objects.create(account=account, name="Outside", slug="outside")
        source = IncomingSource.objects.create(
            project=project, name="Outside", provider="custom", signing_secret="secret"
        )
        self.assertEqual(self.create(source_id=str(source.pk)).status_code, 404)
        user = get_user_model().objects.create_user(username="outsider")
        AccountMembership.objects.create(user=user, account=account, role="developer")
        _, raw = ControlToken.issue(
            user=user, name="outside", expires_at=timezone.now() + timedelta(hours=1)
        )
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
        self.assertEqual(self.poll(session).status_code, 404)
        self.assertEqual(self.post(session, f"events/{event_id}/ack").status_code, 404)

    def test_viewer_and_membership_downgrade_are_denied(self):
        session = self.start()
        for role in ["viewer", "contributor"]:
            self.member.role = role
            self.member.save()
            self.assertEqual(self.create().status_code, 403)
            self.assertEqual(self.poll(session).status_code, 403)

    def test_inactive_project_account_source_user_and_membership(self):
        session = self.start()
        for model in [self.project, self.account, self.source, self.user, self.member]:
            with self.subTest(model=type(model).__name__):
                model.is_active = False
                model.save()
                self.assertIn(self.poll(session).status_code, [401, 404])
                model.is_active = True
                model.save()

    def test_expiry_idle_and_cleanup(self):
        session = self.start()
        LocalForwardingSession.objects.filter(pk=session).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(self.poll(session).status_code, 410)
        second = self.start()
        LocalForwardingSession.objects.filter(pk=second).update(
            last_seen_at=timezone.now() - timedelta(seconds=121)
        )
        self.assertEqual(self.poll(second).status_code, 410)
        self.ingest()
        call_command("prune_local_sessions", verbosity=0)
        self.assertFalse(LocalForwardingSession.objects.exists())
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)

    def test_automatic_cleanup_preserves_active_session_and_ingress(self):
        expired, active = self.start(), self.start()
        self.assertEqual(self.ingest().status_code, 200)
        LocalForwardingSession.objects.filter(pk=expired).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(prune_local_forwarding_sessions(), 1)
        self.assertFalse(LocalForwardingSession.objects.filter(pk=expired).exists())
        self.assertTrue(LocalForwardingSession.objects.filter(pk=active).exists())
        self.assertEqual(LocalForwardingDelivery.objects.count(), 1)
        self.assertEqual(len(self.poll(active).data["events"]), 1)
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)
        self.assertEqual(prune_local_forwarding_sessions(), 0)

    def test_automatic_cleanup_is_disabled_when_either_flag_is_off(self):
        session = self.start()
        LocalForwardingSession.objects.filter(pk=session).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        for flag in ("WEBHOOK_INGRESS_ENABLED", "WEBHOOK_LOCAL_FORWARDING_ENABLED"):
            with self.subTest(flag=flag), override_settings(**{flag: False}):
                self.assertEqual(prune_local_forwarding_sessions(), 0)
                self.assertTrue(LocalForwardingSession.objects.filter(pk=session).exists())

    def test_cap_ttl_and_source_selection(self):
        self.assertEqual(self.client.post(self.base, {}, format="json").status_code, 400)
        for ttl in [0, 3601, -1]:
            self.assertEqual(self.create(ttl_seconds=ttl).status_code, 400)
        for _ in range(3):
            self.start()
        self.assertEqual(self.create().status_code, 409)
        self.assertEqual(len(self.client.get(self.base).data["sessions"]), 3)

    def test_concurrent_sessions_get_independent_acknowledgments(self):
        first, second = self.start(), self.start()
        self.ingest()
        a, b = self.poll(first).data["events"][0], self.poll(second).data["events"][0]
        self.assertEqual(a["event"]["id"], b["event"]["id"])
        event_id = a["event"]["id"]
        self.post(first, f"events/{event_id}/ack")
        self.assertIsNone(LocalForwardingDelivery.objects.get(session_id=second).acknowledged_at)

    def test_rapid_burst_is_batched_and_can_drain(self):
        session = self.start()
        for i in range(24):
            self.assertEqual(self.ingest(i).status_code, 200)
        received = set()
        while events := self.poll(session).data["events"]:
            self.assertLessEqual(len(events), 5)
            for item in events:
                event_id = item["event"]["id"]
                received.add(event_id)
                self.assertEqual(self.post(session, f"events/{event_id}/ack").status_code, 200)
        self.assertEqual(len(received), 24)
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 24)

    def test_overflow_stops_preview_without_touching_delivery_or_usage(self):
        session = self.start()
        with patch("apps.ingress.local_forwarding.MAX_PENDING", 2):
            for i in range(3):
                self.assertEqual(self.ingest(i).status_code, 200)
        self.assertEqual(self.poll(session).status_code, 410)
        self.assertEqual(LocalForwardingDelivery.objects.count(), 2)
        self.assertEqual(LocalForwardingSession.objects.get().stop_reason, "queue_full")
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 3)

    def test_oversize_stops_preview_without_rejecting_ordinary_ingress(self):
        session = self.start()
        self.assertEqual(self.ingest(extra="x" * (65 * 1024)).status_code, 200)
        self.assertEqual(self.poll(session).status_code, 410)
        self.assertFalse(LocalForwardingDelivery.objects.exists())
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)

    def test_destination_delivery_and_metering_are_unchanged(self):
        endpoint = Endpoint.objects.create(
            project=self.project, name="Existing", url="https://example.com/webhooks"
        )
        EventRoute.objects.create(source=self.source, endpoint=endpoint)
        self.start()
        with patch("apps.ingress.views.deliver_event.delay") as scheduled:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.ingest().status_code, 200)
            scheduled.assert_called_once()
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(Event.objects.get().endpoint_id, endpoint.pk)
        usage = UsageMonthly.objects.get()
        self.assertEqual(usage.events_ingested, 1)
        self.assertEqual(usage.delivery_attempts, 0)

    def test_disabled_feature_has_no_queue_or_session_access(self):
        self.start()
        with override_settings(WEBHOOK_LOCAL_FORWARDING_ENABLED=False):
            self.assertEqual(self.create().status_code, 404)
            self.ingest()
        self.assertFalse(LocalForwardingDelivery.objects.exists())

    def test_cannot_ack_unoffered_or_historical_message(self):
        historical = self.ingest(0).data["id"]
        session = self.start()
        current = self.ingest(1).data["id"]
        for event_id in [historical, current, uuid.uuid4()]:
            self.assertEqual(self.post(session, f"events/{event_id}/ack").status_code, 404)

    def test_short_poll_never_accepts_a_blocking_wait(self):
        session = self.start()
        for wait in [1, 15, 16]:
            with self.subTest(wait=wait):
                self.assertEqual(
                    self.post(session, "poll", wait_seconds=wait).status_code, 400
                )
        self.assertEqual(self.poll(session).data, {"events": []})

    def test_stale_poll_lease_rejected(self):
        session = self.start()
        self.assertEqual(self.post(session, "poll", wait_seconds=16).status_code, 400)
        LocalForwardingSession.objects.filter(pk=session).update(
            poll_until=timezone.now() + timedelta(seconds=20)
        )
        self.assertEqual(self.poll(session).status_code, 409)

    def test_rate_limit(self):
        with patch("apps.ingress.forwarding_api.ForwardingThrottle.rate", "1/min"):
            self.assertEqual(self.create().status_code, 201)
            self.assertEqual(self.create().status_code, 429)

    def test_attempt_limit_is_explicit(self):
        session = self.start()
        self.ingest()
        LocalForwardingDelivery.objects.update(attempts=20)
        self.assertEqual(self.poll(session).status_code, 410)

    def test_other_source_in_same_project_is_not_subscribed(self):
        session = self.start()
        source = IncomingSource.objects.create(
            project=self.project, name="Other source", provider="custom", signing_secret="other"
        )
        self.assertEqual(self.ingest(source=source).status_code, 200)
        self.assertEqual(self.poll(session).data["events"], [])

    def test_short_poll_rechecks_mfa_on_each_request(self):
        from apps.controlplane.models import UserMFA

        session = self.start()
        self.member.role = "owner"
        self.member.save()
        self.token.mfa_verified_at = timezone.now()
        self.token.save()
        UserMFA.objects.create(
            user=self.user, encrypted_secret="test-only", confirmed_at=timezone.now()
        )
        self.assertEqual(self.poll(session).status_code, 200)
        UserMFA.objects.filter(user=self.user).delete()
        self.assertEqual(self.poll(session).status_code, 401)
