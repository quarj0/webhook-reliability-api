from datetime import timedelta
from uuid import uuid4

import psycopg
import pytest
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.go_delivery_sync import (
    read_dispatch_projection_receipts,
    record_dispatch_projection_receipts,
    sync_destination_delivery,
    sync_destination_dispatch_policies,
    sync_retry_receiver_identities,
)
from apps.controlplane.go_project_sync import read_locked_configuration, sync_destinations
from apps.controlplane.models import AccountMembership, ControlToken
from apps.destinations.models import DestinationDispatchPolicy
from apps.webhooks.models import Account, Endpoint, Project
from tests.test_go_project_sync import go_intake, staging_project  # noqa: F401


class DestinationDispatchPolicyTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="destination-policy-fixture")
        workspace = Account.objects.create(name="Destination policy", slug="destination-policy")
        self.member = AccountMembership.objects.create(
            account=workspace, user=user, role="developer"
        )
        self.project = Project.objects.create(
            account=workspace,
            name="Project",
            slug="project",
            django_admission_epoch=uuid4(),
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://receiver.example.invalid"
        )
        self.token, raw = ControlToken.issue(
            user=user,
            name="Dashboard session",
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
        self.route = (
            f"/control/v2/projects/{self.project.pk}/"
            f"destinations/{self.endpoint.pk}/delivery-policy/"
        )
        self.desired = {
            "version": 1,
            "concurrency": {"mode": "fixed", "max": 3},
            "rate": {"requests": 60, "period_seconds": 60, "burst": 2},
            "retry": None,
        }

    def check_save(self, desired=None):
        previous = self.client.get(self.route)
        answer = self.client.put(
            self.route,
            self.desired if desired is None else desired,
            format="json",
            HTTP_IF_MATCH=previous["ETag"],
        )
        self.assertEqual(answer.status_code, 202, answer.data)
        self.assertIn("no-store", answer["Cache-Control"])
        self.assertEqual(answer.data["sync_state"], "pending")
        return answer

    def test_if_match_idempotency_and_no_false_effective_state(self):
        before = self.client.get(self.route)
        self.assertEqual(before.data["revision"], 0)
        self.assertEqual(before.data["sync_state"], "inherited")
        self.assertIsNone(before.data["effective"])
        self.assertEqual(self.client.put(self.route, self.desired, format="json").status_code, 428)
        saved = self.check_save()
        self.assertEqual(saved.data["revision"], 1)
        repeated = self.client.put(
            self.route, self.desired, format="json", HTTP_IF_MATCH=saved["ETag"]
        )
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.data["revision"], 1)
        self.assertEqual(
            self.client.put(
                self.route, self.desired, format="json", HTTP_IF_MATCH=before["ETag"]
            ).status_code,
            412,
        )
        self.assertEqual(DestinationDispatchPolicy.objects.count(), 1)

    def test_retry_presets_custom_limits_and_explicit_clear(self):
        retry = {
            "mode": "custom",
            "delays_seconds": [2, 3],
            "max_attempts": 3,
            "max_age_seconds": 60,
        }
        custom = {**self.desired, "retry": retry}
        tag = self.client.get(self.route)["ETag"]
        for invalid in (
            {"mode": "extended", "max_attempts": 2},
            {"mode": "unknown"},
            {**retry, "max_attempts": True},
            {**retry, "max_attempts": 4},
            {**retry, "delays_seconds": [4, 3]},
            {**retry, "delays_seconds": [1.1, 3]},
            {**retry, "delays_seconds": [1, 86401]},
            {**retry, "max_age_seconds": 4},
            {**retry, "max_age_seconds": 604801},
        ):
            with self.subTest(invalid=invalid):
                response = self.client.put(
                    self.route,
                    {**self.desired, "retry": invalid},
                    format="json",
                    HTTP_IF_MATCH=tag,
                )
                self.assertEqual(response.status_code, 400, response.data)
        saved = self.check_save(custom)
        legacy = {key: val for key, val in custom.items() if key != "retry"}
        response = self.client.put(
            self.route,
            legacy,
            format="json",
            HTTP_IF_MATCH=saved["ETag"],
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get(self.route).data["desired"]["retry"], retry)
        self.assertIsNone(self.check_save(self.desired).data["desired"]["retry"])

    @override_settings(CONTROL_V1_COMPAT_ENABLED=True)
    def test_plan_neutral_role_tenant_and_v2_fences(self):
        old = self.route.replace("/control/v2/", "/control/v1/")
        self.assertEqual(self.client.get(old).status_code, 404)
        self.member.role = "viewer"
        self.member.save(update_fields=["role"])
        state = self.client.get(self.route)
        self.assertEqual(state.status_code, 200)
        self.assertEqual(
            self.client.put(
                self.route, self.desired, format="json", HTTP_IF_MATCH=state["ETag"]
            ).status_code,
            403,
        )
        other = Account.objects.create(name="Other", slug="other")
        foreign = Project.objects.create(
            account=other, name="Foreign", slug="foreign", django_admission_epoch=uuid4()
        )
        self.assertEqual(
            self.client.get(self.route.replace(str(self.project.pk), str(foreign.pk))).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(self.route.replace(str(self.endpoint.pk), str(uuid4()))).status_code,
            404,
        )
        self.token.revoke()
        self.assertEqual(self.client.get(self.route).status_code, 401)

    def test_strict_contract_and_scoped_expiring_projection(self):
        tag = self.client.get(self.route)["ETag"]
        for invalid in [
            {**self.desired, "version": True},
            {**self.desired, "untrusted": "unknown"},
            {**self.desired, "concurrency": {"mode": "fixed", "max": 9}},
            {**self.desired, "rate": {"requests": 1.0, "period_seconds": 1, "burst": 1}},
            {**self.desired, "rate": {"requests": 1, "period_seconds": 3, "burst": 1}},
            {**self.desired, "rate": {"requests": 1, "period_seconds": 1, "burst": 2}},
        ]:
            with self.subTest(policy=invalid):
                self.assertEqual(
                    self.client.put(
                        self.route, invalid, format="json", HTTP_IF_MATCH=tag
                    ).status_code,
                    400,
                )
        self.check_save()
        deadline = timezone.now() + timedelta(minutes=1)
        record_dispatch_projection_receipts(
            [
                (
                    uuid4(),
                    self.endpoint.pk,
                    self.project.django_admission_epoch,
                    1,
                    self.desired,
                    deadline,
                )
            ]
        )
        self.assertIsNone(self.client.get(self.route).data["applied_revision"])
        record_dispatch_projection_receipts(
            [
                (
                    self.project.pk,
                    self.endpoint.pk,
                    self.project.django_admission_epoch,
                    1,
                    self.desired,
                    deadline,
                )
            ]
        )
        projected = self.client.get(self.route)
        self.assertEqual(projected.data["effective"], self.desired)
        self.assertEqual(projected.data["applied_revision"], 1)
        self.assertEqual(projected.data["sync_state"], "projected")
        self.check_save({"version": 1, "concurrency": None, "rate": None})
        state = self.client.get(self.route).data
        self.assertEqual(state["sync_state"], "pending")
        self.assertEqual(state["applied_revision"], 1)
        DestinationDispatchPolicy.objects.update(
            applied_until=timezone.now() - timedelta(seconds=1)
        )
        self.assertIsNone(self.client.get(self.route).data["effective"])


@pytest.mark.django_db(transaction=True)
def test_api_desired_configuration_projects_to_the_exact_go_handoff(staging_project, go_intake):  # noqa: F811
    _, dsn = go_intake
    project, foreign = staging_project(), staging_project()
    project.django_admission_epoch = uuid4()
    project.save(update_fields=["django_admission_epoch"])
    endpoint = Endpoint.objects.create(project=project, url="https://example.com", name="Capped")
    other = Endpoint.objects.create(project=foreign, url="https://example.com", name="Unrelated")
    desired = {
        "version": 1,
        "concurrency": {"mode": "adaptive", "max": 4},
        "rate": {"requests": 8, "period_seconds": 1, "burst": 3},
        "retry": {
            "mode": "custom",
            "delays_seconds": [2, 3],
            "max_attempts": 3,
            "max_age_seconds": 60,
        },
    }
    DestinationDispatchPolicy.objects.create(endpoint=endpoint, desired=desired, revision=3)
    DestinationDispatchPolicy.objects.create(endpoint=other, desired=desired, revision=1)
    config = read_locked_configuration(project.pk, b"x" * 32, None, fleet=True)
    assert config.dispatch_policies == ((endpoint.pk, 3, desired),)
    assert read_locked_configuration(project.pk, b"x" * 32, None).dispatch_policies == ()
    handoff = project.django_admission_epoch
    with psycopg.connect(dsn) as target, target.cursor() as cursor:
        # The targeted fixture runs using the normal Go schema loader. The
        # operator-only handoff column is added within this rolled-back fixture.
        cursor.execute(
            "ALTER TABLE hookstride_data.projects ADD COLUMN IF NOT EXISTS "
            "delivery_authority_handoff_epoch uuid"
        )
        cursor.execute(
            """INSERT INTO hookstride_data.projects
                   (id,active,config_expires_at,delivery_authority_handoff_epoch)
               VALUES(%s,true,clock_timestamp()+interval '3 minutes',%s)""",
            (project.pk, handoff),
        )
        sync_destinations(cursor, project.pk, config.destinations)
        sync_destination_delivery(
            cursor, project.pk, config.delivery, config.delivery_replay_policies
        )
        sync_retry_receiver_identities(cursor, project.pk, handoff, config.dispatch_receivers)
        cursor.execute(
            """SELECT retry_receiver_sha256 FROM hookstride_data.destinations
               WHERE project_id=%s AND id=%s""",
            (project.pk, endpoint.pk),
        )
        assert bytes(cursor.fetchone()[0]) == config.dispatch_receivers[0][1]
        sync_destination_dispatch_policies(cursor, project.pk, handoff, config.dispatch_policies)
        sync_destination_dispatch_policies(cursor, project.pk, handoff, config.dispatch_policies)
        receipts = read_dispatch_projection_receipts(
            cursor, project.pk, handoff, config.dispatch_policies
        )
        assert len(receipts) == 1 and receipts[0][:5] == (
            project.pk,
            endpoint.pk,
            handoff,
            3,
            desired,
        )
        assert (
            read_dispatch_projection_receipts(cursor, project.pk, uuid4(), config.dispatch_policies)
            == ()
        )
        assert DestinationDispatchPolicy.objects.get(pk=endpoint.pk).applied_revision is None
        with pytest.raises(RuntimeError, match="lost its scope or revision"):
            sync_destination_dispatch_policies(
                cursor, project.pk, handoff, ((other.pk, 3, desired),)
            )
        with pytest.raises(RuntimeError, match="lost its scope or revision"):
            sync_destination_dispatch_policies(
                cursor, project.pk, handoff, ((endpoint.pk, 2, desired),)
            )
        cleared = {"version": 1, "concurrency": None, "rate": None}
        sync_destination_dispatch_policies(
            cursor, project.pk, handoff, ((endpoint.pk, 4, cleared),)
        )
        cursor.execute(
            """SELECT revision,mode,max_concurrency,requests,period_seconds,burst
               FROM hookstride_data.destination_delivery_policies WHERE project_id=%s""",
            (project.pk,),
        )
        assert cursor.fetchall() == [(4, None, None, None, None, None)]
        target.rollback()
