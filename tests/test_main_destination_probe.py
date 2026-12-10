from datetime import timedelta
from unittest.mock import MagicMock, patch

import httpx
from celery.exceptions import TimeoutError as CeleryTimeout
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.destinations.filtered_probe import probe_destination_url, seal_probe_url
from apps.webhooks.models import Account, Project

PROBE_URL = "https://receiver.example.com/webhook?fixture=private"
PROXY = "http://egress:3128"


@override_settings(WEBHOOK_EGRESS_PROXY=PROXY)
class DestinationProbeWorkerTests(SimpleTestCase):
    @patch("apps.destinations.filtered_probe.httpx.HTTPTransport")
    def test_one_verified_head_through_fixed_filter_does_not_read_body(self, transport):
        request_handler = transport.return_value.__enter__.return_value.handle_request
        response = request_handler.return_value
        response.status_code = 302
        self.assertEqual(
            probe_destination_url(seal_probe_url(PROBE_URL)),
            {"available": True, "reachable": False, "status": 302},
        )
        transport.assert_called_once_with(proxy=PROXY, trust_env=False)
        request_handler.assert_called_once()
        outbound = request_handler.call_args.args[0]
        self.assertEqual(outbound.method, "HEAD")
        self.assertEqual(str(outbound.url), PROBE_URL)
        self.assertEqual(outbound.content, b"")
        self.assertNotIn("Authorization", outbound.headers)
        self.assertNotIn("Cookie", outbound.headers)
        self.assertEqual(set(outbound.extensions["timeout"].values()), {3.0})
        response.read.assert_not_called()
        response.close.assert_called_once()

    @patch("apps.destinations.filtered_probe.httpx.HTTPTransport")
    def test_fails_closed_for_unsafe_urls_and_unsealed_requests(self, transport):
        for url in (
            "https://127.0.0.1/webhook",
            "http://receiver.example.com/webhook",
            "https://receiver.example.com:8443/webhook",
            "https://user:pass@receiver.example.com/webhook",
        ):
            with self.subTest(url=url):
                self.assertEqual(
                    probe_destination_url(seal_probe_url(url)),
                    {"available": False},
                )
        self.assertEqual(probe_destination_url(PROBE_URL), {"available": False})
        transport.assert_not_called()

    @patch("apps.destinations.filtered_probe.httpx.HTTPTransport")
    def test_transport_errors_report_unreachable_without_url(self, transport):
        transport.return_value.__enter__.return_value.handle_request.side_effect = (
            httpx.ConnectError(PROBE_URL)
        )
        self.assertEqual(
            probe_destination_url(seal_probe_url(PROBE_URL)),
            {"available": True, "reachable": False, "status": None},
        )

    @override_settings(WEBHOOK_EGRESS_PROXY="")
    @patch("apps.destinations.filtered_probe.httpx.HTTPTransport")
    def test_no_proxy_does_not_open_a_connection(self, transport):
        self.assertEqual(
            probe_destination_url(seal_probe_url(PROBE_URL)),
            {"available": False},
        )
        transport.assert_not_called()


@override_settings(
    WEBHOOK_EGRESS_PROXY=PROXY,
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class DestinationProbeAPITests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.workspace = Account.objects.create(name="Fixtures", slug="destination-probe")
        cls.project = Project.objects.create(account=cls.workspace, name="Project", slug="first")
        cls.other_project = Project.objects.create(
            account=cls.workspace, name="Another", slug="second",
        )
        foreign = Account.objects.create(name="Foreign", slug="probe-foreign")
        cls.foreign = Project.objects.create(account=foreign, name="Foreign", slug="third")
        cls.developer = get_user_model().objects.create_user("probe-developer")
        cls.other_developer = get_user_model().objects.create_user("second-probe-developer")
        cls.viewer = get_user_model().objects.create_user("probe-viewer")
        for user, role in (
            (cls.developer, "developer"),
            (cls.other_developer, "developer"),
            (cls.viewer, "viewer"),
        ):
            AccountMembership.objects.create(account=cls.workspace, user=user, role=role)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def client_for(self, user):
        _, token = ControlToken.issue(
            user=user, name="Probe test", expires_at=timezone.now() + timedelta(minutes=10),
        )
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Bearer " + token)
        return client

    def post_probe(self, client, project=None, url=PROBE_URL):
        target = project or self.project
        return client.post(
            reverse("control-destination-reachability", args=[target.pk]),
            {"url": url},
            format="json",
        )

    def test_partitions_legacy_required_flag_from_the_advisory_capability(self):
        client = self.client_for(self.developer)
        path = reverse("control-project-detail", args=[self.project.pk])
        live = client.get(path)
        self.assertEqual(live.status_code, 200, live.data)
        self.assertIs(live.data["destination_reachability"], False)
        self.assertIs(live.data["destination_reachability_required"], False)
        self.assertIs(live.data["destination_live_url_check"], True)
        with override_settings(WEBHOOK_EGRESS_PROXY=""):
            self.assertIs(client.get(path).data["destination_live_url_check"], False)
            self.assertEqual(self.post_probe(client).status_code, 404)

    @patch("apps.destinations.reachability.probe_destination_url.apply_async")
    def test_scope_and_url_rejection_before_queueing(self, queue):
        self.assertEqual(self.post_probe(APIClient()).status_code, 401)
        self.assertEqual(self.post_probe(self.client_for(self.viewer)).status_code, 403)
        client = self.client_for(self.developer)
        self.assertEqual(self.post_probe(client, self.foreign).status_code, 404)
        self.assertEqual(self.post_probe(client, url="https://127.0.0.1/").status_code, 400)
        self.assertEqual(self.post_probe(client, url="http://example.com/").status_code, 400)
        queue.assert_not_called()

    @patch("apps.destinations.reachability.probe_destination_url.apply_async")
    def test_encrypted_ephemeral_dispatch_returns_only_sanitized_result(self, queue):
        worker = MagicMock()
        worker.get.return_value = {
            "available": True, "reachable": True, "status": 204, "private": PROBE_URL,
        }
        queue.return_value = worker
        client = self.client_for(self.developer)
        response = self.post_probe(client)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, {"reachable": True, "status": 204})
        self.assertEqual(response["Cache-Control"], "no-store")
        kwargs = queue.call_args.kwargs
        self.assertNotIn(PROBE_URL, repr(kwargs))
        self.assertEqual(kwargs["expires"], 6)
        self.assertIs(kwargs["retry"], False)
        worker.get.assert_called_once_with(timeout=6, propagate=False)

        worker.get.side_effect = CeleryTimeout(PROBE_URL)
        unavailable = self.post_probe(client)
        self.assertEqual(unavailable.status_code, 503)
        self.assertNotIn(PROBE_URL, str(unavailable.data))

    @patch("apps.destinations.reachability.probe_destination_url.apply_async")
    def test_throttle_is_shared_across_tokens_and_projects_for_same_actor(self, queue):
        queue.return_value.get.return_value = {
            "available": True, "reachable": False, "status": None,
        }
        client = self.client_for(self.developer)
        for _ in range(15):
            self.assertEqual(self.post_probe(client).status_code, 200)
        alternate = self.client_for(self.developer)
        self.assertEqual(self.post_probe(alternate, self.other_project).status_code, 429)
        self.assertEqual(queue.call_count, 15)
        self.assertEqual(self.post_probe(self.client_for(self.other_developer)).status_code, 200)
