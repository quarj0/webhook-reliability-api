import base64
import json
import time
from copy import copy
from datetime import timedelta
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event as ThreadEvent
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.destinations.go_studio_session import CONTRACT, QUICK_WORKFLOW, _exchange
from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project

# Fixed test-only signer; production never uses test defaults.
FIXTURE_SEED = b"9" * 32
ENCODED_SEED = base64.urlsafe_b64encode(FIXTURE_SEED).decode("ascii").rstrip("=")
PUBLIC = Ed25519PrivateKey.from_private_bytes(FIXTURE_SEED).public_key()


@override_settings(
    GO_STUDIO_PRIVATE_ORIGIN="http://hookstride-go-dashboard:8092",
    GO_STUDIO_SIGNING_SEED=ENCODED_SEED,
    GO_STUDIO_SIGNING_KEY_ID="fixture",
)
class GoStudioSessionTests(TestCase):
    def setUp(self):
        # Database rollback may reuse a user PK, but it does not roll back DRF's
        # application cache. Use a fresh in-process rate-limit bucket per case.
        self.enterContext(override_settings(CACHES={
            **settings.CACHES,
            "default": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                "LOCATION": f"go-studio-session-test-{uuid4()}",
            },
        }))
        self.user = get_user_model().objects.create_user(username="session-studio-developer")
        self.workspace = Account.objects.create(name="Studio fixture", slug="studio-fixture")
        self.member = AccountMembership.objects.create(
            account=self.workspace,
            user=self.user,
            role="developer",
        )
        self.project = Project.objects.create(
            account=self.workspace,
            name="Production",
            slug="production",
            django_admission_epoch=uuid4(),
        )
        self.destination = Endpoint.objects.create(
            project=self.project,
            name="Fixture HTTP",
            url="https://receiver.example.invalid/",
        )
        self.token, token = ControlToken.issue(
            user=self.user,
            name="Dashboard session",
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + token)
        root = f"/control/v2/projects/{self.project.pk}/destinations/{self.destination.pk}/go-test/"
        self.studio, self.quick = root + "studio/session/", root + "session/"
        self.request_id = str(uuid4())
        self.event_id = str(uuid4())
        self.draft = {
            "request_id": self.request_id,
            "workflow": "test_studio_v1",
            "event_type": "fixture.custom",
            "payload_json": '{"value":9007199254740993}',
        }
        self.calls = []
        self.foreign_receipt = False

    def go(self, request):
        self.assertEqual(request.method, "POST")
        self.assertIsNone(request.headers.get("Authorization"))
        self.assertIsNone(request.headers.get("X-Hookstride-Delivery-Key"))
        self.assertEqual(request.headers["X-Hookstride-Studio-Key-Id"], "fixture")
        PUBLIC.verify(
            base64.urlsafe_b64decode(request.headers["X-Hookstride-Studio-Signature"] + "=="),
            request.content,
        )
        body = json.loads(request.content)
        scope = {
            "project": str(self.project.pk),
            "workspace": str(self.workspace.pk),
            "destination": str(self.destination.pk),
            "handoff": str(self.project.django_admission_epoch),
        }
        self.assertEqual(request.url.host, "hookstride-go-dashboard")
        self.assertEqual(request.url.path, f"/internal/v2/dashboard/studio/{body['action']}/")
        self.assertEqual(body["contract"], CONTRACT)
        self.assertEqual({key: body[key] for key in scope}, scope)
        self.assertEqual(body["expires_at"] - body["issued_at"], 20)
        self.assertGreater(body["expires_at"], int(time.time()))
        self.calls.append(body)
        reply = {"contract": CONTRACT, **scope, "generation": 19}
        action = body["action"]
        if action == "capability":
            self.assertEqual(body["generation"], 0)
        else:
            self.assertEqual(body["generation"], 19)
            self.assertEqual(body["request_id"], self.request_id)
            self.assertEqual(
                body["payload_sha256"], sha256(body["payload_json"].encode()).hexdigest()
            )
            reply.update(
                id=self.event_id, request_id=self.request_id, event_type=body["event_type"]
            )
        if self.foreign_receipt:
            reply["destination"] = str(uuid4())
        return httpx.Response(
            200 if action == "capability" else 201,
            headers={"X-Hookstride-Data-Plane": "go"},
            stream=httpx.ByteStream(json.dumps(reply).encode()),
        )

    def mock_go(self):
        return patch(
            "apps.destinations.go_studio_session._client",
            side_effect=lambda: httpx.AsyncClient(transport=httpx.MockTransport(self.go)),
        )

    def test_private_deadline_denies_slow_headers_and_trickled_dispatch_body(self):
        # Real localhost socket with input fragments faster than the HTTPX
        # per-read timeout. Only a total cancellation deadline can stop this.
        mode = ["headers"]
        actions = []
        disconnected = ThreadEvent()
        scope = {
            "project": str(self.project.pk), "workspace": str(self.workspace.pk),
            "destination": str(self.destination.pk),
            "handoff": str(self.project.django_admission_epoch),
        }
        event_id = self.event_id

        class SlowPeer(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                command = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                action = command["action"]
                actions.append(action)
                value = {"contract": CONTRACT, **scope, "generation": 19}
                status = b"200 OK"
                if action != "capability":
                    value.update(id=event_id, request_id=command["request_id"],
                                 event_type=command["event_type"])
                    status = b"201 Created"
                body = json.dumps(value).encode()
                headers = (
                    b"HTTP/1.1 " + status + b"\r\nX-Hookstride-Data-Plane: go\r\n"
                    + b"Content-Length: " + str(len(body)).encode() + b"\r\n"
                    + b"Connection: close\r\n\r\n"
                )
                try:
                    if mode[0] == "headers":
                        fragments, tail = headers, body
                    elif action == "dispatch":
                        self.connection.sendall(headers)
                        fragments, tail = body, b""
                    else:
                        self.connection.sendall(headers + body)
                        return
                    for byte in fragments:
                        self.connection.sendall(bytes([byte]))
                        time.sleep(0.04)
                    self.connection.sendall(tail)
                except OSError:
                    disconnected.set()

        with ThreadingHTTPServer(("127.0.0.1", 0), SlowPeer) as peer:
            thread = Thread(target=peer.serve_forever, daemon=True)
            thread.start()
            try:
                origin = f"http://127.0.0.1:{peer.server_port}"
                with (
                    patch("apps.destinations.go_studio_session._origin", return_value=origin),
                    patch("apps.destinations.go_studio_session._PRIVATE_TOTAL_TIMEOUT", 0.45),
                ):
                    started = time.monotonic()
                    response = self.client.get(self.studio)
                    self.assertEqual(response.status_code, 503)
                    self.assertLess(time.monotonic() - started, 2)
                    self.assertTrue(disconnected.wait(2), "late header socket was not closed")
                    disconnected.clear()
                    mode[0] = "dispatch"
                    started = time.monotonic()
                    response = self.client.post(self.studio, self.draft, format="json")
                    self.assertEqual(response.status_code, 503)
                    self.assertLess(time.monotonic() - started, 2)
                    self.assertIn("Retry the same test", response.data["detail"])
                    self.assertTrue(disconnected.wait(2), "late body socket was not closed")
            finally:
                peer.shutdown()
                thread.join(timeout=2)
        self.assertEqual(actions, ["capability", "capability", "dispatch"])
        self.assertEqual(APIKey.objects.count(), 0)
        self.assertEqual(Event.objects.count(), 0)

    def test_deeply_nested_private_receipt_remains_uncertain_without_duplicate_dispatch(self):
        # A response can be bounded in bytes yet exceed the JSON decoder's
        # recursion allowance. Do not emit a 500 or invent nonacceptance.
        malformed = b"[" * 4000 + b"0" + b"]" * 4000
        self.assertLessEqual(len(malformed), 8192)

        def upstream(request):
            normal = self.go(request)
            if self.calls[-1]["action"] == "dispatch":
                return httpx.Response(
                    201, headers={"X-Hookstride-Data-Plane": "go"},
                    stream=httpx.ByteStream(malformed),
                )
            return normal

        def recursion_decoder(value):
            # Different supported Python decoder versions either reject deep
            # nesting or return a list. Exercise the recursive failure too.
            if bytes(value) == malformed:
                raise RecursionError("synthetic decoder recursion limit")
            return json.loads(value)

        for decoder in (json.loads, recursion_decoder):
            with (
                self.subTest(decoder=decoder),
                patch("apps.destinations.go_studio_session._decode_receipt", side_effect=decoder),
                patch(
                    "apps.destinations.go_studio_session._client",
                    side_effect=lambda: httpx.AsyncClient(transport=httpx.MockTransport(upstream)),
                ),
            ):
                before = len(self.calls)
                response = self.client.post(self.studio, self.draft, format="json")
                self.assertEqual(response.status_code, 503)
                self.assertIn("Retry the same test", response.data["detail"])
                self.assertEqual(
                    [call["action"] for call in self.calls[before:]], ["capability", "dispatch"],
                )
        self.assertEqual(APIKey.objects.count(), 0)
        self.assertEqual(Event.objects.count(), 0)

    def test_capability_rechecks_role_target_handoff_and_token_after_private_reply(self):
        # A persisted handoff is intentionally immutable on PostgreSQL.
        # Exercise the defensive stale-observation guard with a different
        # in-memory scope returned by the second membership resolution;
        # never disable or bypass the actual admission epoch database fence.
        stale_project = copy(self.project)
        stale_project.django_admission_epoch = uuid4()
        with (
            self.mock_go(),
            patch(
                "apps.destinations.go_studio_session.get_project_membership",
                side_effect=[(self.project, self.member), (stale_project, self.member)],
            ),
        ):
            stale = self.client.get(self.studio)
            self.assertEqual(stale.status_code, 503)
            self.assertNotIn("dispatch", stale.data)

        changes = [
            (lambda: AccountMembership.objects.filter(pk=self.member.pk).update(role="viewer"),
             lambda: AccountMembership.objects.filter(pk=self.member.pk).update(role="developer"),
             403),
            (lambda: Endpoint.objects.filter(pk=self.destination.pk).update(is_active=False),
             lambda: Endpoint.objects.filter(pk=self.destination.pk).update(is_active=True),
             404),
            (lambda: Project.objects.filter(pk=self.project.pk).update(is_active=False),
             lambda: Project.objects.filter(pk=self.project.pk).update(is_active=True),
             404),
            (lambda: self.token.revoke(), lambda: None, 401),
        ]
        for mutate, restore, expected in changes:
            def revoke_after_exchange(*args, mutate=mutate):
                response = _exchange(*args)
                mutate()  # Keep every DB operation in this Django caller thread.
                return response

            with (
                self.subTest(expected=expected),
                self.mock_go(),
                patch("apps.destinations.go_studio_session._exchange",
                      side_effect=revoke_after_exchange),
            ):
                denied = self.client.get(self.studio)
                self.assertEqual(denied.status_code, expected, denied.data)
                self.assertNotIn("dispatch", denied.data)
            restore()
        self.assertEqual([call["action"] for call in self.calls], ["capability"] * 5)
        self.assertEqual(APIKey.objects.count(), 0)
        self.assertEqual(Event.objects.count(), 0)

    def test_signed_session_issues_custom_and_fixed_quick_commands_without_project_keys(self):
        with self.mock_go():
            capability = self.client.get(self.studio)
            self.assertEqual(capability.status_code, 200)
            self.assertEqual(capability.data["authorization"], "dashboard_session")
            self.assertEqual(capability.data["dispatch"], "live")
            custom = self.client.post(self.studio, self.draft, format="json")
            self.assertEqual(custom.status_code, 202, custom.data)
            self.assertEqual(custom.data["id"], self.event_id)
            self.assertEqual(self.calls[-1]["action"], "dispatch")
            self.assertEqual(self.calls[-1]["payload_json"], self.draft["payload_json"])
            quick = self.client.post(self.quick, {"request_id": self.request_id}, format="json")
            self.assertEqual(quick.status_code, 202, quick.data)
            self.assertEqual(quick.data["workflow"], QUICK_WORKFLOW)
            self.assertEqual(self.calls[-1]["action"], "quick")
            self.assertEqual(self.calls[-1]["event_type"], "webhook.test")
            self.assertEqual(self.calls[-1]["payload_json"], '{"source":"destination_setup"}')
        self.assertEqual(APIKey.objects.count(), 0)
        self.assertEqual(Event.objects.count(), 0)

    @override_settings(GO_DASHBOARD_ORIGIN="https://go.fixture.invalid")
    @patch("apps.destinations.go_test.uses_go_history", return_value=True)
    def test_legacy_quick_keyed_call_moves_to_canonical_v2_without_post_fallback(self, _history):
        _, key = APIKey.issue(project=self.project, name="Disposable legacy compatibility key")
        calls = []

        def upstream(request):
            calls.append(request)
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, "/api/v2/events/")
            self.assertEqual(request.headers["Authorization"], f"Bearer {key}")
            self.assertEqual(
                request.headers["Idempotency-Key"], f"destination-test:{self.request_id}",
            )
            self.assertEqual(json.loads(request.content), {
                "endpoint": str(self.destination.pk),
                "event_type": "webhook.test",
                "payload": {"source": "destination_setup"},
            })
            if len(calls) == 2:
                raise httpx.ReadTimeout("Synthetic uncertain result", request=request)
            return httpx.Response(201, headers={"X-Hookstride-Data-Plane": "go"}, json={
                "id": self.event_id, "endpoint": str(self.destination.pk),
                "event_type": "webhook.test",
            })

        target = self.quick.removesuffix("session/")
        with (
            httpx.Client(transport=httpx.MockTransport(upstream)) as go,
            patch("apps.destinations.go_test._client", go),
        ):
            def send():
                return self.client.post(
                    target, {"request_id": self.request_id}, format="json",
                    HTTP_X_HOOKSTRIDE_DELIVERY_KEY=key,
                )

            accepted = send()
            self.assertEqual(accepted.status_code, 202, accepted.data)
            self.assertEqual(accepted.data, {"id": self.event_id})
            uncertain = send()
            self.assertEqual(uncertain.status_code, 503)
            self.assertIn("same request ID", uncertain.data["detail"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(Event.objects.count(), 0)

    def test_no_live_call_for_wrong_role_workspace_inactive_target_or_revoked_session(self):
        foreign = Account.objects.create(name="Other", slug="studio-other")
        other = Project.objects.create(
            account=foreign,
            name="Other",
            slug="other",
            django_admission_epoch=uuid4(),
        )
        other_destination = Endpoint.objects.create(
            project=other,
            name="Other HTTP",
            url="https://receiver.example.invalid/other",
        )
        with self.mock_go():
            crossed = self.studio.replace(str(self.destination.pk), str(other_destination.pk))
            self.assertEqual(self.client.post(crossed, self.draft, format="json").status_code, 404)
            crossed = crossed.replace(str(self.project.pk), str(other.pk))
            self.assertEqual(self.client.post(crossed, self.draft, format="json").status_code, 404)
            self.member.role = "viewer"
            self.member.save(update_fields=["role"])
            self.assertEqual(
                self.client.post(self.studio, self.draft, format="json").status_code, 403
            )
            self.member.role = "developer"
            self.member.save(update_fields=["role"])
            self.destination.is_active = False
            self.destination.save(update_fields=["is_active"])
            self.assertEqual(
                self.client.post(self.studio, self.draft, format="json").status_code, 404
            )
            self.token.revoke()
            self.assertEqual(self.client.get(self.studio).status_code, 401)
        self.assertEqual(self.calls, [])

    def test_same_session_can_check_two_production_projects_but_not_cross_targets(self):
        first = self.studio
        with self.mock_go():
            self.assertEqual(self.client.get(first).status_code, 200)
            self.project = Project.objects.create(
                account=self.workspace, name="Second", slug="second",
                django_admission_epoch=uuid4(),
            )
            self.destination = Endpoint.objects.create(
                project=self.project, name="Second HTTP", url="https://second.example.invalid/",
            )
            path = (
                f"/control/v2/projects/{self.project.pk}/destinations/{self.destination.pk}/"
                "go-test/studio/session/"
            )
            self.assertEqual(self.client.get(path).status_code, 200)
            cross = path.replace(str(self.destination.pk), self.calls[0]["destination"])
            self.assertEqual(self.client.get(cross).status_code, 404)
            self.assertEqual(len(self.calls), 2)
            self.assertNotEqual(self.calls[0]["project"], self.calls[1]["project"])

    def test_readiness_diagnostics_are_private_and_do_not_include_response_or_secrets(self):
        module = "apps.destinations.go_studio_session"
        for result, expected in (
            ((401, {"detail": "sensitive-body"}), "Go HTTP 401"),
            (httpx.ConnectError("sensitive-body"), "ConnectError"),
            ((200, {"detail": "sensitive-body"}), "receipt"),
        ):
            with self.subTest(expected), patch(
                module + "._exchange", side_effect=[result],
            ), self.assertLogs(module, level="WARNING") as logs:
                response = self.client.get(self.studio)
                self.assertEqual(response.status_code, 503)
                self.assertNotIn(expected, str(response.data))
                self.assertIn(expected, str(logs.output))
                self.assertNotIn("sensitive-body", str(logs.output))
                self.assertNotIn(ENCODED_SEED, str(logs.output))

    def test_fail_closed_if_signer_missing_or_scope_receipt_mismatches_and_no_key_fallback(self):
        with self.mock_go():
            with override_settings(GO_STUDIO_SIGNING_SEED=""):
                self.assertEqual(self.client.get(self.studio).status_code, 503)
            for origin in (
                "https://public.example.invalid/",
                "https://hookstride-go-dashboard:8092",
                "http://hookstride-go-dashboard:8093",
                "http://other-private:8092",
                "http://user@hookstride-go-dashboard:8092",
                "http://hookstride-go-dashboard:8092/external",
            ):
                with self.subTest(origin=origin), override_settings(
                    GO_STUDIO_PRIVATE_ORIGIN=origin,
                ):
                    self.assertEqual(
                        self.client.post(self.studio, self.draft, format="json").status_code, 503,
                    )
            self.assertEqual(self.calls, [])
            self.assertEqual(
                self.client.post(
                    self.studio,
                    self.draft,
                    format="json",
                    HTTP_X_HOOKSTRIDE_DELIVERY_KEY="test-invalid",
                ).status_code,
                400,
            )
            self.assertEqual(
                self.client.post(self.quick, self.draft, format="json").status_code, 400
            )
            self.assertEqual(self.calls, [])
            self.foreign_receipt = True
            self.assertEqual(
                self.client.post(self.studio, self.draft, format="json").status_code, 503
            )
        self.assertEqual([row["action"] for row in self.calls], ["capability"])

    @patch("apps.destinations.go_test.uses_go_history", return_value=True)
    def test_keyed_and_session_requests_share_the_bounded_studio_budget(self, _history):
        keyed = self.quick.removesuffix("session/")
        with self.mock_go():
            for _ in range(14):
                response = self.client.get(self.studio)
                self.assertEqual(response.status_code, 200)
            # The key is deliberately absent: even rejected attempts use the
            # same bounded user budget on both dashboard entry points.
            self.assertEqual(
                self.client.post(keyed, {"request_id": self.request_id}, format="json").status_code,
                400,
            )
            limited = self.client.post(self.studio, self.draft, format="json")
        self.assertEqual(limited.status_code, 429)
        self.assertGreater(int(limited["Retry-After"]), 0)
        self.assertEqual([call["action"] for call in self.calls], ["capability"] * 14)

    @override_settings(CONTROL_V1_COMPAT_ENABLED=True)
    def test_v2_only_and_account_management_credentials_cannot_dispatch(self):
        session_url = self.studio.replace("/control/v2/", "/control/v1/", 1)
        with self.mock_go():
            self.assertEqual(
                self.client.post(session_url, self.draft, format="json").status_code, 404
            )
            _, bad_token = ControlToken.issue(
                user=self.user,
                name="Dashboard generated token",
                expires_at=timezone.now() + timedelta(minutes=5),
            )
            self.client.credentials(HTTP_AUTHORIZATION="Bearer " + bad_token)
            self.assertEqual(
                self.client.post(self.studio, self.draft, format="json").status_code, 403
            )
            self.assertEqual(self.client.get(self.quick).status_code, 403)
        self.assertEqual(self.calls, [])
