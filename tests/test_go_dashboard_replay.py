import json
from datetime import timedelta
from unittest.mock import MagicMock, patch
from uuid import uuid4

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.go_dashboard_replay_key import (
    publish_dashboard_replay_key,
    replay_credential,
)
from apps.controlplane.models import (
    AccountMembership,
    ControlToken,
    ProjectSubscription,
    WorkspaceAuditEvent,
)
from apps.webhooks.models import Account, Event, Project
from tests.project_fixtures import grant_test_team

SECRET = "whrr_" + "ab" * 32
CANONICAL_GO = {"X-Hookstride-Data-Plane": "go", "X-Hookstride-Private-Replay-V2": "1"}


@override_settings(GO_DASHBOARD_REPLAY_TOKEN=SECRET, GO_DASHBOARD_ORIGIN="http://go.private.test:8088")
class GoDashboardReplayTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="replay-developer")
        self.account = Account.objects.create(name="Replay fixture", slug="replay-fixture")
        self.member = AccountMembership.objects.create(
            account=self.account, user=self.user, role="developer",
        )
        self.project = Project.objects.create(
            account=self.account, name="Project", slug="project", django_admission_epoch=uuid4(),
        )
        self.token, raw = ControlToken.issue(
            user=self.user, name="Dashboard session",
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
        self.event = str(uuid4())
        self.new_event = str(uuid4())
        self.request_id = str(uuid4())
        self.single = f"/control/v2/projects/{self.project.pk}/events/{self.event}/replay/"
        self.bulk = f"/control/v2/projects/{self.project.pk}/events/bulk-replay/"
        self.sent = []
        self.response_status = 201
        self.response_item = {
            "source_event_id": self.event, "event_id": self.new_event, "status": 201,
        }

    def bridge(self, request):
        self.sent.append(request)
        token, _ = replay_credential(
            self.project.pk, self.account.pk, self.project.django_admission_epoch,
        )
        self.assertEqual(request.headers["Authorization"], "Bearer " + token)
        self.assertEqual(request.headers["X-Hookstride-Project"], str(self.project.pk))
        self.assertEqual(request.headers["X-Hookstride-Workspace"], str(self.account.pk))
        self.assertEqual(
            request.headers["X-Hookstride-Handoff"], str(self.project.django_admission_epoch),
        )
        self.assertEqual(request.url.host, "go.private.test")
        if request.method == "GET":
            return httpx.Response(200, headers=CANONICAL_GO, json={
                "project": str(self.project.pk), "single": True, "bulk": True, "max_batch": 25,
            })
        self.assertEqual(request.headers["Idempotency-Key"], self.request_id)
        return httpx.Response(
            self.response_status, headers=CANONICAL_GO,
            json=self.response_item,
        )

    def bridge_client(self):
        return patch(
            "apps.events.go_dashboard_replay._client",
            httpx.Client(transport=httpx.MockTransport(self.bridge)),
        )

    def test_free_manual_replay_charges_only_go_and_reuses_receipt(self):
        with self.bridge_client():
            caps = self.client.get(self.bulk)
            self.assertEqual(caps.status_code, 200)
            self.assertTrue(caps.data["manual_available"])
            self.assertFalse(caps.data["available"])
            result = self.client.post(self.single, {"request_id": self.request_id}, format="json")
            self.assertEqual(result.status_code, 201, result.data)
            self.assertEqual(result.data, {
                "source_id": self.event, "id": self.new_event, "status": 201,
            })
            self.assertEqual(json.loads(self.sent[-1].content), {"event_ids": [self.event]})
            self.assertEqual(self.sent[-1].url.path, "/internal/v2/dashboard-replay/single/")
            self.response_status = self.response_item["status"] = 200
            result = self.client.post(self.single, {"request_id": self.request_id}, format="json")
            self.assertEqual(result.status_code, 200)
        self.assertEqual(Event.objects.count(), 0)
        self.assertEqual(WorkspaceAuditEvent.objects.filter(
            account=self.account, action="project.go_manual_replay_requested",
        ).count(), 1)

    def test_global_replay_secret_authorizes_every_commissioned_plan_without_pilot(self):
        projects = []
        for i, plan in enumerate(("free", "flex", "team", "free", "flex", "team")):
            user = get_user_model().objects.create_user(username=f"plan-wide-replay-{i}")
            account = Account.objects.create(name=f"Tenant {i}", slug=f"tenant-replay-{i}")
            AccountMembership.objects.create(account=account, user=user, role="developer")
            project = Project.objects.create(
                account=account, name="Project", slug="project", django_admission_epoch=uuid4(),
            )
            if plan != "free":
                ProjectSubscription.objects.create(
                    project=project, provider="direct", plan_code=plan, status="active",
                )
            _, raw = ControlToken.issue(user=user, name="Dashboard", expires_at=(
                timezone.now() + timedelta(minutes=5)
            ))
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
            projects.append((project, plan, client))

        seen = []
        def bridge(request):
            project_id = request.headers["X-Hookstride-Project"]
            project, plan, _ = next(row for row in projects if str(row[0].pk) == project_id)
            token, digest = replay_credential(
                project.pk, project.account_id, project.django_admission_epoch,
            )
            self.assertEqual(request.headers["Authorization"], "Bearer " + token)
            self.assertEqual(request.headers["X-Hookstride-Workspace"], str(project.account_id))
            self.assertEqual(
                request.headers["X-Hookstride-Handoff"], str(project.django_admission_epoch),
            )
            seen.append(digest)
            return httpx.Response(200, headers=CANONICAL_GO, json={
                "project": project_id, "single": True, "bulk": plan != "free", "max_batch": 25,
            })

        with override_settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)), patch(
            "apps.events.go_dashboard_replay._client",
            httpx.Client(transport=httpx.MockTransport(bridge)),
        ):
            for project, plan, client in projects:
                caps = client.get(f"/control/v2/projects/{project.pk}/events/bulk-replay/")
                self.assertEqual(caps.status_code, 200)
                self.assertTrue(caps.data["manual_available"])
                self.assertEqual(caps.data["available"], plan != "free")
                self.assertEqual(caps.data["included"], plan != "free")
            foreign = projects[0][2].get(
                f"/control/v2/projects/{projects[1][0].pk}/events/bulk-replay/",
            )
            self.assertEqual(foreign.status_code, 404)
        self.assertEqual(len(seen), 6)
        self.assertEqual(len(set(seen)), 6)

    def test_wrong_role_foreign_workspace_and_revocation_block_before_go(self):
        other = Account.objects.create(name="Other", slug="replay-other")
        outside = Project.objects.create(account=other, name="Other", slug="other",
                                         django_admission_epoch=uuid4())
        with self.bridge_client():
            response = self.client.post(
                f"/control/v2/projects/{outside.pk}/events/{self.event}/replay/",
                {"request_id": self.request_id}, format="json",
            )
            self.assertEqual(response.status_code, 404)
            self.member.role = "viewer"
            self.member.save(update_fields=["role"])
            response = self.client.post(self.single, {"request_id": self.request_id}, format="json")
            self.assertEqual(response.status_code, 403)
            self.member.role = "developer"
            self.member.save(update_fields=["role"])
            self.token.revoke()
            response = self.client.post(self.single, {"request_id": self.request_id}, format="json")
            self.assertEqual(response.status_code, 401)
        self.assertEqual(self.sent, [])

    def test_uncertain_result_pins_selection_and_no_legacy_fallback(self):
        self.response_status = 503
        self.response_item = {"code": "REQUEST_UNCONFIRMED"}
        with self.bridge_client():
            response = self.client.post(self.single, {"request_id": self.request_id}, format="json")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(WorkspaceAuditEvent.objects.filter(
                account=self.account, action="project.go_manual_replay_requested",
            ).count(), 1)
            changed = self.client.post(
                self.single.replace(self.event, str(uuid4())),
                {"request_id": self.request_id}, format="json",
            )
            self.assertEqual(changed.status_code, 400)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(Event.objects.count(), 0)

    def test_old_binary_never_advertises_canonical_writer_or_retries_mutation_at_legacy(self):
        def old_binary(request):
            self.sent.append(request)
            self.assertTrue(request.url.path.startswith("/internal/v2/dashboard-replay/"))
            return httpx.Response(404, headers={"X-Hookstride-Data-Plane": "go"})

        with patch(
            "apps.events.go_dashboard_replay._client",
            httpx.Client(transport=httpx.MockTransport(old_binary)),
        ):
            caps = self.client.get(self.bulk)
            self.assertEqual(caps.status_code, 200)
            self.assertFalse(caps.data["manual_available"])
            result = self.client.post(self.single, {"request_id": self.request_id}, format="json")
            self.assertEqual(result.status_code, 503)
        self.assertEqual([request.method for request in self.sent], ["GET", "POST"])
        self.assertEqual(self.sent[-1].headers["Idempotency-Key"], self.request_id)
        # A retry on the upgraded binary preserves the same audited selection.
        with self.bridge_client():
            result = self.client.post(self.single, {"request_id": self.request_id}, format="json")
            self.assertEqual(result.status_code, 201)
        self.assertEqual(WorkspaceAuditEvent.objects.filter(
            account=self.account, action="project.go_manual_replay_requested",
        ).count(), 1)
        self.assertEqual(Event.objects.count(), 0)

    def test_bulk_is_paid_bounded_and_returns_partial_confirmed_receipts(self):
        second = str(uuid4())
        body = {"request_id": self.request_id, "event_ids": [self.event, second]}
        with self.bridge_client():
            result = self.client.post(self.bulk, body, format="json")
            self.assertEqual(result.status_code, 403)
            self.assertEqual(len(self.sent), 0)
            grant_test_team(self.account, self.project)
            result = self.client.post(
                self.bulk, {**body, "event_ids": [str(uuid4()) for _ in range(26)]}, format="json",
            )
            self.assertEqual(result.status_code, 400)
            self.assertEqual(len(self.sent), 0)
            sorted_ids = sorted(body["event_ids"])
            self.response_status = 200
            self.response_item = {"results": [
                {"source_event_id": sorted_ids[0], "event_id": self.new_event, "status": 201},
                {"source_event_id": sorted_ids[1], "status": 429, "code": "EVENT_QUOTA_EXCEEDED"},
            ]}
            result = self.client.post(self.bulk, body, format="json")
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(result.data["queued"], 1)
            self.assertEqual(len(result.data["results"]), 2)
            self.assertEqual(result.data["results"][1]["code"], "EVENT_QUOTA_EXCEEDED")
        self.assertEqual(Event.objects.count(), 0)

    @override_settings(GO_DASHBOARD_REPLAY_TOKEN="", WEBHOOK_INGRESS_ENCRYPTION_KEY="")
    def test_missing_separate_secret_never_calls_go(self):
        with self.bridge_client():
            result = self.client.post(self.single, {"request_id": self.request_id}, format="json")
            self.assertEqual(result.status_code, 503)
        self.assertEqual(self.sent, [])

    @override_settings(
        GO_DASHBOARD_REPLAY_TOKEN="",
        WEBHOOK_INGRESS_ENCRYPTION_KEY="MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=",
    )
    def test_automatic_replay_credential_is_stable_and_handoff_bound(self):
        scope = (self.project.pk, self.account.pk, self.project.django_admission_epoch)
        result = replay_credential(*scope)
        self.assertEqual(result, replay_credential(*scope))
        self.assertNotEqual(result, replay_credential(*scope[:2], uuid4()))
        self.assertNotEqual(result, replay_credential(*scope, SECRET))

    def test_projection_binds_distinct_credential_and_deletes_on_missing_secret(self):
        token, digest = replay_credential(
            self.project.pk, self.account.pk, self.project.django_admission_epoch,
        )
        self.assertTrue(token.startswith("whrr_"))
        self.assertNotEqual(token, SECRET)
        with self.assertRaises(ValueError):
            replay_credential(
                self.project.pk, self.account.pk, self.project.django_admission_epoch,
                "whdr_" + "ab" * 32,
            )
        cursor = MagicMock()
        cursor.fetchone.return_value = ("dashboard_replay_keys",)
        cursor.rowcount = 1
        publish_dashboard_replay_key(
            cursor, self.project.pk, self.account.pk, self.project.django_admission_epoch,
            bulk_allowed=False,
        )
        self.assertEqual(cursor.execute.call_args.args[1], (
            digest, False, self.project.pk, self.account.pk, self.project.django_admission_epoch,
        ))
        with override_settings(GO_DASHBOARD_REPLAY_TOKEN="", WEBHOOK_INGRESS_ENCRYPTION_KEY=""):
            publish_dashboard_replay_key(
                cursor, self.project.pk, self.account.pk, self.project.django_admission_epoch,
                bulk_allowed=True,
            )
            self.assertIn("DELETE FROM", cursor.execute.call_args.args[0])


# Exercise actual SAML handoff and MFA, not a mocked membership-only session.
# pytest discovers the shared signed-login fixture imported here.
from tests.test_saml_workspace_login import (  # noqa: E402
    _complete,
    _start_and_sign,
    configured,  # noqa: F401
)


@pytest.mark.django_db
def test_saml_signed_replay_stays_in_its_workspace(configured, tmp_path, settings):  # noqa: F811
    from urllib.parse import parse_qs, urlencode, urlsplit

    workspace, second, own, other, member, *_ = configured
    own.django_admission_epoch = uuid4()
    own.save(update_fields=["django_admission_epoch"])
    other.django_admission_epoch = uuid4()
    other.save(update_fields=["django_admission_epoch"])
    settings.GO_DASHBOARD_REPLAY_TOKEN = SECRET
    settings.GO_DASHBOARD_ORIGIN = "https://go.private.test"
    client, acs, payload = _start_and_sign(configured, tmp_path)
    response = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True,
    )
    assert response.status_code == 302
    challenge = parse_qs(urlsplit(response["Location"]).fragment)["challenge"][0]
    completed = _complete(client, challenge)
    assert completed.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {completed.data['token']}")
    source, accepted, request_id = map(str, (uuid4(), uuid4(), uuid4()))
    calls = []

    def bridge(request):
        calls.append(request)
        assert request.headers["X-Hookstride-Project"] == str(own.pk)
        assert request.headers["X-Hookstride-Workspace"] == str(workspace.pk)
        assert request.headers["X-Hookstride-Handoff"] == str(own.django_admission_epoch)
        return httpx.Response(201, headers=CANONICAL_GO, json={
            "source_event_id": source, "event_id": accepted, "status": 201,
        })

    with patch("apps.events.go_dashboard_replay._client", httpx.Client(
        transport=httpx.MockTransport(bridge),
    )):
        body = {"request_id": request_id}
        response = client.post(
            f"/control/v2/projects/{own.pk}/events/{source}/replay/",
            body, format="json", secure=True,
        )
        assert response.status_code == 201, response.data
        response = client.post(
            f"/control/v2/projects/{other.pk}/events/{source}/replay/",
            body, format="json", secure=True,
        )
        assert response.status_code == 403
        member.is_active = False
        member.save(update_fields=["is_active", "updated_at"])
        response = client.post(
            f"/control/v2/projects/{own.pk}/events/{source}/replay/",
            body, format="json", secure=True,
        )
        assert response.status_code == 401
    assert len(calls) == 1
    assert second.pk != workspace.pk
