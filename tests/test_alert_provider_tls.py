"""Real local TLS/CONNECT acceptance of every supported alert channel.

No provider network calls. The local CONNECT endpoint terminates TLS using an
ephemeral fixture CA, accepts only known synthetic hosts, and never opens an
outbound network connection. Provider API formatting, fanout, and retry
behavior go through the same production worker and transport code.
"""

import base64
import hashlib
import hmac
import json
import socket
import ssl
import threading
from collections import Counter
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.alerts.models import (
    AlertChannelDelivery,
    FailureAlertOutbox,
    FailureAlertPreference,
    FailureAlertRateWindow,
    ProjectAlertPolicy,
)
from apps.alerts.tasks import deliver_failure_alerts, queue_failure
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project

WEBHOOK_SECRET = "fixture-webhook-notification-secret-only"
RESEND_KEY = "fixture-resend-key-not-real"
PAGERDUTY_KEY = "abc1" * 8
DISCORD_TOKEN = "test" * 8
TEAMS_TOKEN = "x" * 43
SLACK_TOKEN = "FixtureSlackToken"
HOSTS = {
    "hooks.slack.com": "slack",
    "discord.com": "discord",
    "defaultabc.environment.api.powerplatform.com": "teams",
    "events.pagerduty.com": "pagerduty",
    "alerts.example.net": "webhook",
    "api.resend.com": "email",
}
TEAM_PATH = (
    "/powerautomate/automations/direct/workflows/"
    + "abc1" * 8
    + "/triggers/manual/paths/invoke?api-version=1&sp=%2Ftriggers%2Fmanual%2Frun&sv=1.0&sig="
    + TEAMS_TOKEN
)
TARGETS = {
    "slack": {"url": "https://hooks.slack.com/services/T123/B456/" + SLACK_TOKEN},
    "discord": {"url": "https://discord.com/api/webhooks/123456789012345678/" + DISCORD_TOKEN},
    "teams": {"url": "https://defaultabc.environment.api.powerplatform.com" + TEAM_PATH},
    "pagerduty": {"routing_key": PAGERDUTY_KEY},
    "webhook": {"url": "https://alerts.example.net/wire", "secret": WEBHOOK_SECRET},
}
CHANNELS = {*TARGETS, "email"}


def tls_contexts(directory):
    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Hookstride test-only CA")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_cert_sign=True,
                crl_sign=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "fixture only")]))
        .issuer_name(ca_name)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(host) for host in HOSTS]), critical=False
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    leaf_path = Path(directory) / "server.pem"
    key_path = Path(directory) / "private.pem"
    leaf_path.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        leaf_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.minimum_version = ssl.TLSVersion.TLSv1_2
    server_context.load_cert_chain(leaf_path, key_path)
    client_context = ssl.create_default_context(
        cadata=ca.public_bytes(serialization.Encoding.PEM).decode()
    )
    client_context.minimum_version = ssl.TLSVersion.TLSv1_2
    return server_context, client_context


class QuietHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass


class FixtureProvider(QuietHandler):
    def do_POST(self):
        host = self.headers["Host"]
        kind = HOSTS[host]
        body = self.rfile.read(int(self.headers["Content-Length"]))
        with self.server.lock:
            self.server.requests.append((kind, self.path, dict(self.headers.items()), body))
            self.server.counts[kind] += 1
            attempt = self.server.counts[kind]
        first_status = {"email": 429, "webhook": 503, "slack": 302}
        status = first_status.get(kind, 200) if attempt == 1 else 200
        payload = b""
        if kind == "email" and status == 200:
            payload = json.dumps({"id": "not-a-receipt" if attempt == 2 else str(uuid4())}).encode()
        if kind == "pagerduty":
            status = 202
        if kind in {"webhook", "discord"} and status == 200:
            status = 204
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "https://must-not-follow.invalid/leak")
        if status == 429:
            self.send_header("Retry-After", "1")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class FixtureConnect(QuietHandler):
    def do_CONNECT(self):  # noqa: N802
        if self.path not in {host + ":443" for host in HOSTS}:
            self.server.denied.append(self.path)
            self.send_error(403)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.flush()
        with self.server.context.wrap_socket(self.connection, server_side=True) as conn:
            FixtureProvider(conn, self.client_address, self.server)


class FixtureProxy(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, context):
        super().__init__(("127.0.0.1", 0), FixtureConnect)
        self.context = context
        self.requests = []
        self.counts = Counter()
        self.denied = []
        self.lock = threading.Lock()


@override_settings(
    HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False,
    HOOKSTRIDE_SLACK_ALERT_PLANS=("team",),
    HOOKSTRIDE_WEBHOOK_ALERT_PLANS=("team",),
    WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(bytes(32)).decode(),
    SUPPORT_EMAIL_FROM="fixture@example.net",
    RESEND_API_KEY=RESEND_KEY,
)
class AlertProviderTLSAcceptanceTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(
            username="fixture-alert-owner@example.net",
            email="fixture-alert-owner@example.net",
        )
        account = Account.objects.create(name="Isolated alerts", slug="isolated-alerts")
        self.project = Project.objects.create(account=account, name="Alerts", slug="alerts")
        ProjectSubscription.objects.update_or_create(
            project=self.project,
            defaults={"provider": "direct", "plan_code": "team"},
        )
        ProjectAlertPolicy.objects.update_or_create(
            project=self.project,
            defaults={"included_per_hour": 5},
        )
        AccountMembership.objects.create(
            account=account,
            user=self.owner,
            role=AccountMembership.Role.OWNER,
        )
        UserMFA.objects.create(
            user=self.owner,
            encrypted_secret="test-only",
            confirmed_at=timezone.now(),
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project,
            name="Fixture",
            url="https://private-receiver.example.net/secret",
        )
        FailureAlertPreference.objects.create(project=self.project, owner=self.owner, enabled=True)
        _, raw = ControlToken.issue(
            user=self.owner,
            name="Fixture",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
        self.base = f"/control/v2/projects/{self.project.pk}/alerts/"

    def test_all_six_channels_real_tls_retry_redaction_and_activity(self):
        with TemporaryDirectory() as cert_dir:
            server_tls, client_tls = tls_contexts(cert_dir)
            proxy = FixtureProxy(server_tls)
            thread = threading.Thread(target=proxy.serve_forever, daemon=True)
            thread.start()
            try:
                self.exercise_proxy(proxy, client_tls)
            finally:
                proxy.shutdown()
                proxy.server_close()
                thread.join(timeout=2)
        self.assertFalse(proxy.denied)

    def exercise_proxy(self, proxy, client_tls):
        origin = f"http://127.0.0.1:{proxy.server_port}"
        original_async = httpx.AsyncClient
        original_dns = socket.getaddrinfo
        original_connect = socket.socket.connect
        original_connect_ex = socket.socket.connect_ex

        def local_connect(sock, address):
            if address != ("127.0.0.1", proxy.server_port):
                raise AssertionError("Test attempted a non-fixture socket connection")
            return original_connect(sock, address)

        def local_connect_ex(sock, address):
            if address != ("127.0.0.1", proxy.server_port):
                raise AssertionError("Test attempted a non-fixture socket connection")
            return original_connect_ex(sock, address)

        def fixture_dns(host, port, *args, **kwargs):
            if host in HOSTS:
                # DNS validation is exercised with a public-address observation;
                # actual transport is pinned to the local CONNECT fixture only.
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
            if host != "127.0.0.1":
                raise AssertionError("Test attempted a non-fixture hostname lookup")
            return original_dns(host, port, *args, **kwargs)

        def isolated_async(*args, **kwargs):
            self.assertEqual(kwargs["proxy"], origin)
            self.assertFalse(kwargs["follow_redirects"])
            self.assertFalse(kwargs["trust_env"])
            return original_async(*args, verify=client_tls, **kwargs)

        def isolated_email(url, **kwargs):
            self.assertEqual(url, "https://api.resend.com/emails")
            with httpx.Client(
                proxy=origin, verify=client_tls, trust_env=False, follow_redirects=False
            ) as client:
                return client.post(url, **kwargs)

        with (
            self.settings(WEBHOOK_EGRESS_PROXY=origin),
            patch(
                "apps.webhooks.security.socket.getaddrinfo",
                side_effect=fixture_dns,
            ),
            patch.object(socket.socket, "connect", local_connect),
            patch.object(socket.socket, "connect_ex", local_connect_ex),
        ):
            for kind, credentials in TARGETS.items():
                response = self.client.put(
                    self.base + f"channels/{kind}/",
                    credentials,
                    format="json",
                )
                self.assertEqual(response.status_code, 200, response.data)
                for credential in credentials.values():
                    self.assertNotIn(credential, str(response.data))
                response = self.client.patch(
                    self.base + f"channels/{kind}/",
                    {"enabled": True},
                    format="json",
                )
                self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(
                {row["kind"] for row in response.data["channels"] if row["enabled"]}, CHANNELS
            )
            event = Event.objects.create(
                endpoint=self.endpoint,
                event_type="sensitive.event.name",
                payload={"secret": "private-event-content"},
                status=Event.Status.FAILED,
                terminal_http_failure_status=503,
            )
            DeliveryAttempt.objects.create(event=event, attempt_number=1, status_code=503)
            self.assertTrue(queue_failure(event.pk))
            self.assertFalse(queue_failure(event.pk))
            parent = FailureAlertOutbox.objects.get(event=event)
            pending = {"slack", "email", "webhook"}
            with (
                patch("apps.alerts.transport.httpx.AsyncClient", side_effect=isolated_async),
                patch(
                    "apps.alerts.tasks.httpx.post",
                    side_effect=isolated_email,
                ),
            ):
                deliver_failure_alerts()
                self.assertEqual(
                    set(
                        AlertChannelDelivery.objects.filter(
                            failure=parent, status="pending"
                        ).values_list("channel_kind", flat=True)
                    ),
                    pending,
                )
                self.assertEqual(proxy.counts, Counter({kind: 1 for kind in CHANNELS}))
                deliver_failure_alerts()
                self.assertEqual(proxy.counts, Counter({kind: 1 for kind in CHANNELS}))
                AlertChannelDelivery.objects.filter(failure=parent, status="pending").update(
                    next_attempt_at=timezone.now() - timedelta(seconds=1),
                )
                deliver_failure_alerts()
                # A successful HTTP status without a trackable Resend receipt is
                # still uncertain; preserve the same idempotency key and retry.
                self.assertEqual(
                    AlertChannelDelivery.objects.get(failure=parent, channel_kind="email").status,
                    "pending",
                )
                self.assertEqual(
                    proxy.counts,
                    Counter({kind: 2 if kind in pending else 1 for kind in CHANNELS}),
                )
                AlertChannelDelivery.objects.filter(
                    failure=parent,
                    channel_kind="email",
                    status="pending",
                ).update(next_attempt_at=timezone.now() - timedelta(seconds=1))
                deliver_failure_alerts()
                deliver_failure_alerts()
            parent.refresh_from_db()
            self.assertEqual(parent.status, "sent")
            self.assertEqual(
                proxy.counts,
                Counter(
                    {
                        kind: 3 if kind == "email" else 2 if kind in pending else 1
                        for kind in CHANNELS
                    }
                ),
            )
            self.assertEqual(
                FailureAlertRateWindow.objects.get(project=self.project).reserved_count, 1
            )
            self.assertEqual(
                dict(
                    AlertChannelDelivery.objects.filter(failure=parent).values_list(
                        "channel_kind", "attempts"
                    )
                ),
                dict(proxy.counts),
            )

            activity = self.client.get(self.base + "activity/recent/")
            self.assertEqual(activity.status_code, 200, activity.data)
            self.assertEqual(activity["Cache-Control"], "private, no-store")
            self.assertEqual({row["channel"] for row in activity.data["rows"]}, CHANNELS)
            self.assertTrue(all(row["status"] == "sent" for row in activity.data["rows"]))
            self.assertNotIn(self.owner.email, str(activity.data))
            for secret in (
                WEBHOOK_SECRET,
                RESEND_KEY,
                PAGERDUTY_KEY,
                SLACK_TOKEN,
                DISCORD_TOKEN,
                TEAMS_TOKEN,
            ):
                self.assertNotIn(secret, str(activity.data))

            email_keys = []
            webhook_ids = []
            for kind, path, headers, raw in proxy.requests:
                body = json.loads(raw)
                for secret in (
                    "private-event-content",
                    self.endpoint.url,
                    event.event_type,
                    WEBHOOK_SECRET,
                    RESEND_KEY,
                ):
                    self.assertNotIn(secret, str(body))
                if kind == "email":
                    self.assertEqual(body["to"], [self.owner.email])
                    self.assertEqual(headers["Authorization"], "Bearer " + RESEND_KEY)
                    self.assertEqual(path, "/emails")
                    email_keys.append(headers["Idempotency-Key"])
                elif kind == "slack":
                    self.assertFalse(body["unfurl_links"])
                    self.assertFalse(body["unfurl_media"])
                elif kind == "discord":
                    self.assertEqual(body["allowed_mentions"], {"parse": []})
                elif kind == "teams":
                    self.assertEqual(body["attachments"][0]["content"]["type"], "AdaptiveCard")
                elif kind == "pagerduty":
                    self.assertEqual(path, "/v2/enqueue")
                    self.assertEqual(body["routing_key"], PAGERDUTY_KEY)
                    self.assertEqual(body["event_action"], "trigger")
                    self.assertIn(str(parent.pk), body["dedup_key"])
                else:
                    self.assertEqual(body["type"], "delivery.failed")
                    self.assertEqual(headers["X-Hookstride-Notification-ID"], str(parent.pk))
                    expected = hmac.new(
                        WEBHOOK_SECRET.encode(),
                        headers["X-Hookstride-Timestamp"].encode() + b"." + raw,
                        hashlib.sha256,
                    ).hexdigest()
                    self.assertEqual(headers["X-Hookstride-Signature"], "sha256=" + expected)
                    webhook_ids.append(body["id"])
            self.assertEqual(email_keys, ["hookstride-terminal-failure-" + str(parent.pk)] * 3)
            self.assertEqual(webhook_ids, [str(parent.pk)] * 2)
