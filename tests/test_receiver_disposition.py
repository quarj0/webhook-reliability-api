from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import psycopg
import pytest
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.go_receiver_disposition import publish_receiver_dispositions
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.destinations.models import ReceiverDispositionIntent
from apps.destinations.receiver_disposition import destination_receiver_fingerprint
from apps.security.mfa import _encrypt
from apps.webhooks.models import Account, Endpoint, Project
from tests.test_go_project_sync import go_intake  # noqa: F401


def setup_disposition():
    workspace = Account.objects.create(name="Held delivery", slug=f"hold-{uuid4()}")
    project = Project.objects.create(
        account=workspace,
        name="Managed",
        slug="managed",
        django_admission_epoch=uuid4(),
    )
    endpoint = Endpoint.objects.create(
        project=project,
        name="Receiver",
        url="https://example.com/receiver",
    )
    owner = get_user_model().objects.create_user(username=f"owner-fixture-{uuid4()}")
    member = AccountMembership.objects.create(account=workspace, user=owner, role="owner")
    UserMFA.objects.create(
        user=owner,
        encrypted_secret=_encrypt("ABCDEFGHIJKLMNOPABCDEFGHIJKLMNOP"),
        confirmed_at=timezone.now(),
    )
    token, raw = ControlToken.issue(
        user=owner,
        name="Dashboard session",
        expires_at=timezone.now() + timedelta(minutes=10),
        mfa_verified=True,
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
    return project, endpoint, member, token, client


def path(project, endpoint, event_id):
    return (
        f"/control/v2/projects/{project.pk}/destinations/{endpoint.pk}/"
        f"events/{event_id}/receiver-disposition/"
    )


def scope_proof(project, endpoint, event_id, *, wire=True):
    return {
        "project": str(project.pk),
        "destination": str(endpoint.pk),
        "event": str(event_id),
        "receiver_generation": 2,
        "matches_configured_receiver": True,
        "destination_active": True,
        "live_lease": False,
        "wire_contract_proven": wire,
    }


def payload(event_id, *, action="retarget"):
    return {
        "event_id": str(event_id),
        "receiver_generation": 2,
        "request_id": str(uuid4()),
        "action": action,
        "confirm": "send_to_current_receiver" if action == "retarget" else "discard_accepted_event",
    }


class ReceiverDispositionAPITests(TestCase):
    def setUp(self):
        self.project, self.endpoint, self.member, self.token, self.client = setup_disposition()
        self.event = uuid4()
        self.url = path(self.project, self.endpoint, self.event)
        self.proof = scope_proof(self.project, self.endpoint, self.event)

    @override_settings(CONTROL_V1_COMPAT_ENABLED=True)
    def test_admin_intent_is_scoped_mfa_verified_and_confirmation_required(self):
        with patch(
            "apps.destinations.receiver_disposition.read_disposition_hold", return_value=self.proof
        ):
            self.assertEqual(self.client.get(self.url.replace("/v2/", "/v1/")).status_code, 404)
            foreign = self.url.replace(str(self.project.pk), str(uuid4()))
            self.assertEqual(
                self.client.post(foreign, payload(self.event), format="json").status_code, 404
            )
            changed = {**payload(self.event), "confirm": "invalid"}
            self.assertEqual(self.client.post(self.url, changed, format="json").status_code, 400)
            changed = {**payload(self.event), "receiver_generation": 1}
            self.assertEqual(self.client.post(self.url, changed, format="json").status_code, 409)
            changed = payload(uuid4())
            self.assertEqual(self.client.post(self.url, changed, format="json").status_code, 400)
            self.member.role = "developer"
            self.member.save(update_fields=["role"])
            self.assertEqual(
                self.client.post(self.url, payload(self.event), format="json").status_code, 403
            )
            self.member.role = "admin"
            self.member.save(update_fields=["role"])
            ready = self.client.get(self.url)
            self.assertEqual(ready.status_code, 200)
            self.assertTrue(ready.data["retarget_available"])
            self.assertNotIn("fingerprint", ready.data)
            self.assertFalse(ReceiverDispositionIntent.objects.exists())

    def test_unknown_wire_contract_is_read_only_except_confirmed_discard(self):
        snapshot = {**self.proof, "wire_contract_proven": False}
        request = payload(self.event, action="discard")
        with patch(
            "apps.destinations.receiver_disposition.read_disposition_hold", return_value=snapshot
        ):
            response = self.client.get(self.url)
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.data["retarget_available"])
            self.assertTrue(response.data["discard_available"])
            self.assertEqual(
                self.client.post(self.url, payload(self.event), format="json").status_code, 409
            )
            response = self.client.post(self.url, request, format="json")
        self.assertEqual(response.status_code, 202, response.data)
        self.assertEqual(response.data["state"], "pending")
        with patch("apps.destinations.receiver_disposition.read_disposition_hold") as check:
            again = self.client.post(self.url, request, format="json")
            check.assert_not_called()
        self.assertEqual(again.status_code, 202)
        self.assertEqual(ReceiverDispositionIntent.objects.count(), 1)
        reused = {**request, "action": "retarget", "confirm": "send_to_current_receiver"}
        self.assertEqual(self.client.post(self.url, reused, format="json").status_code, 409)


@pytest.fixture
def target_with_receiver_handoff(go_intake):  # noqa: F811
    _, dsn = go_intake
    with psycopg.connect(dsn, autocommit=True) as target, target.cursor() as cursor:
        # The shared ordinary fixture does not normally have this operator
        # bootstrap field. Restore that schema even if this test fails.
        exists = cursor.execute(
            """SELECT EXISTS(SELECT FROM pg_attribute
                WHERE attrelid='hookstride_data.projects'::regclass
                  AND attname='delivery_authority_handoff_epoch' AND NOT attisdropped)"""
        ).fetchone()[0]
        if not exists:
            cursor.execute(
                "ALTER TABLE hookstride_data.projects ADD COLUMN "
                "delivery_authority_handoff_epoch uuid"
            )
        try:
            yield target
        finally:
            if not exists:
                cursor.execute(
                    "ALTER TABLE hookstride_data.projects DROP COLUMN "
                    "delivery_authority_handoff_epoch"
                )


@pytest.mark.django_db(transaction=True)
def test_publisher_rechecks_role_and_reconciles_real_commit(target_with_receiver_handoff):
    target = target_with_receiver_handoff
    project, endpoint, member, token, client = setup_disposition()
    workspace = project.account_id
    handoff = project.django_admission_epoch
    eligible, revoked = uuid4(), uuid4()
    current_digest = destination_receiver_fingerprint(endpoint)
    p, d = project.pk, endpoint.pk
    with target.cursor() as cursor:
        cursor.execute(
            """INSERT INTO hookstride_data.projects
                   (id,active,config_expires_at,delivery_authority_handoff_epoch)
               VALUES(%s,true,clock_timestamp()+interval '4 minutes',%s)""",
            (p, handoff),
        )
        cursor.execute(
            "INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) "
            "VALUES(%s,%s)",
            (p, workspace),
        )
        cursor.execute(
            "INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)", (p, d)
        )
        cursor.execute(
            "UPDATE hookstride_data.destinations SET retry_receiver_sha256=%s "
            "WHERE project_id=%s AND id=%s",
            (b"p" * 32, p, d),
        )
        for e in [eligible, revoked]:
            cursor.execute(
                """INSERT INTO hookstride_data.events
                       (id,project_id,destination_id,event_type,payload)
                   VALUES(%s,%s,%s,'test.held','{}')""",
                (e, p, d),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.delivery_outbox "
                "(event_id,scope_project,scope_destination) "
                "VALUES(%s,%s,%s)",
                (e, p, d),
            )
            cursor.execute(
                "UPDATE hookstride_data.events "
                "SET dispatch_block_reason='receiver_identity_changed' "
                "WHERE id=%s",
                (e,),
            )
        cursor.execute(
            "UPDATE hookstride_data.destinations SET retry_receiver_sha256=%s "
            "WHERE project_id=%s AND id=%s",
            (current_digest, p, d),
        )
        for e in (eligible, revoked):
            with patch(
                "apps.destinations.receiver_disposition.read_disposition_hold",
                return_value=scope_proof(project, endpoint, e),
            ):
                answer = client.post(
                    path(project, endpoint, e), payload(e, action="discard"), format="json"
                )
            assert answer.status_code == 202, answer.data

        approved = ReceiverDispositionIntent.objects.get(event_id=eligible)
        stopped = ReceiverDispositionIntent.objects.get(event_id=revoked)
        invalid, _ = ControlToken.issue(
            user=member.user,
            name="Dashboard session",
            mfa_verified=True,
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        stopped.token = invalid
        stopped.save(update_fields=["token"])
        invalid.revoke()
        publish_receiver_dispositions(target, workspace, [p], handoff)
        approved.refresh_from_db()
        stopped.refresh_from_db()
        assert approved.state == "applied"
        assert stopped.state == "rejected" and stopped.reason == "authorization_changed"
        cursor.execute(
            "SELECT status,terminal_reason FROM hookstride_data.events WHERE id=%s",
            (eligible,),
        )
        assert cursor.fetchone() == ("failed", "receiver_change_discarded")
        cursor.execute("SELECT status FROM hookstride_data.events WHERE id=%s", (revoked,))
        assert cursor.fetchone() == ("pending",)

        # Simulate losing only the source acknowledgement after Go committed.
        approved.state = "pending"
        approved.save(update_fields=["state"])
        token.revoke()
        publish_receiver_dispositions(target, workspace, [p], handoff)
        approved.refresh_from_db()
        assert approved.state == "applied"  # Confirm, never apply for a revoked actor.
        cursor.execute(
            "SELECT count(*) FROM hookstride_data.receiver_disposition_receipts WHERE event_id=%s",
            (eligible,),
        )
        assert cursor.fetchone() == (1,)
