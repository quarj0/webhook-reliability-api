from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator
from rest_framework.test import APIClient

from apps.alerts.incident_rules import VerifiedIncidentWindow, evaluate_verified_window
from apps.alerts.models import (
    AlertChannelDelivery,
    FailureAlertOutbox,
    FailureAlertPreference,
    FailureAlertRateWindow,
    IncidentAlertOccurrence,
    IncidentAlertRule,
    IncidentAlertState,
    ProjectAlertChannel,
    ProjectAlertChannelMode,
    RecoveryAlertOutbox,
)
from apps.alerts.quota_crossings import (
    GrantPeriod,
    QuotaCrossingState,
    SettledGrantObservation,
    quota_crossings,
)
from apps.controlplane.account_erasure import purge_django
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.webhooks.models import Account, Endpoint, Project
from config.control_urls import control_urlpatterns

KIND = "failure_rate_bps"
RULE = {
    "enabled": True, "enter_threshold": 8000, "exit_threshold": 3000,
    "window_seconds": 60, "min_samples": 5, "open_windows": 2, "close_windows": 2,
}


def fixture(label="incident"):
    owner = get_user_model().objects.create_user(
        username=f"{label}@example.test", email=f"{label}@example.test",
    )
    account = Account.objects.create(name="Incident", slug=f"{label}-rules")
    project = Project.objects.create(
        account=account, name="Incident", slug="incident", django_admission_epoch=uuid4(),
    )
    endpoint = Endpoint.objects.create(
        project=project, name="Endpoint", url="https://receiver.example.test/hook",
    )
    member = AccountMembership.objects.create(account=account, user=owner, role="owner")
    UserMFA.objects.create(user=owner, encrypted_secret="fixture", confirmed_at=timezone.now())
    FailureAlertPreference.objects.create(project=project, owner=owner, enabled=True)
    _, token = ControlToken.issue(
        user=owner, name="Dashboard session", mfa_verified=True,
        expires_at=timezone.now() + timedelta(hours=1),
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer " + token)
    path = (f"/control/v2/projects/{project.pk}/destinations/{endpoint.pk}/"
            f"incident-alert-rules/{KIND}/")
    return client, project, endpoint, member, path


def configured(client, path):
    response = client.put(path, {**RULE, "expected_revision": 0}, format="json")
    assert response.status_code == 201, response.data
    assert response.data["dispatch_state"] == "configuration_only"
    return IncidentAlertRule.objects.get(pk=response.data["rule"]["id"])


def start_after_now():
    return timezone.now().replace(second=0, microsecond=0) + timedelta(minutes=2)


def window(rule, start, value, samples=10):
    end = start + timedelta(minutes=1)
    return VerifiedIncidentWindow(
        rule.project_id, rule.destination_id, rule.revision, rule.kind,
        start, end, end, value, samples,
    )


def observe(rule, observation, *, delay=1):
    return evaluate_verified_window(
        rule.pk, observation, now=observation.end + timedelta(seconds=delay),
    )


class IncidentAlertSchemaTests(SimpleTestCase):
    def test_collection_and_detail_schema_have_distinct_supported_operations(self):
        patterns = [
            entry for entry in control_urlpatterns()
            if getattr(entry, "name", "") in {
                "control-project-incident-alert-rules", "control-project-incident-alert-rule",
            }
        ]
        schema = SchemaGenerator(patterns=patterns).get_schema(public=True)
        operations = {path: {
            method: data["operationId"] for method, data in methods.items()
        } for path, methods in schema["paths"].items()}
        self.assertEqual(len(operations), 2)
        collection = next(methods for path, methods in operations.items() if "{kind}" not in path)
        detail = next(methods for path, methods in operations.items() if "{kind}" in path)
        self.assertEqual(collection, {"get": "control_v2_incident_alert_rules_list"})
        self.assertEqual(detail, {
            "get": "control_v2_incident_alert_rule_retrieve",
            "put": "control_v2_incident_alert_rule_replace",
        })


class IncidentAlertRuleTests(TestCase):
    def setUp(self):
        self.client, self.project, self.endpoint, self.member, self.path = fixture()

    def test_explicit_typed_configuration_owner_project_channel_and_revision(self):
        response = self.client.get(self.path)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["rule"])
        self.assertEqual(response.data["dispatch_state"], "configuration_only")
        self.assertEqual(self.client.get(self.path.replace("/v2/", "/v1/")).status_code, 404)
        self.assertEqual(self.client.put(
            self.path.removesuffix(KIND + "/"), {**RULE, "expected_revision": 0}, format="json",
        ).status_code, 405)
        for patch in (
            {"enter_threshold": True}, {"enter_threshold": 10001}, {"exit_threshold": 8000},
            {"window_seconds": 61}, {"min_samples": 0}, {"open_windows": 1},
            {"close_windows": 25}, {"unexpected": "field"},
        ):
            self.assertEqual(self.client.put(
                self.path, {**RULE, **patch, "expected_revision": 0}, format="json",
            ).status_code, 400)
        self.assertFalse(IncidentAlertRule.objects.exists())
        rule = configured(self.client, self.path)
        self.assertEqual(rule.revision, 1)
        self.assertEqual(self.client.put(
            self.path, {**RULE, "expected_revision": 0}, format="json",
        ).status_code, 409)
        same = self.client.put(self.path, {**RULE, "expected_revision": 1}, format="json")
        self.assertEqual(same.data["rule"]["revision"], 1)
        self.assertEqual(self.client.get(self.path.removesuffix(KIND + "/")).data["rules"][0]["id"],
                         str(rule.pk))
        sibling = Project.objects.create(account=self.project.account, name="Sibling", slug="sib")
        self.assertEqual(self.client.get(self.path.replace(str(self.project.pk), str(sibling.pk)))
                         .status_code, 404)
        self.member.role = "viewer"
        self.member.save(update_fields=["role"])
        self.assertEqual(self.client.get(self.path).status_code, 403)
        self.member.role = "owner"
        self.member.save(update_fields=["role"])
        ProjectAlertChannelMode.objects.create(project=self.project)
        ProjectAlertChannel.objects.create(
            project=self.project, owner=rule.owner, kind="slack", enabled=True,
            ciphertext="fixture",
        )
        self.assertEqual(self.client.put(
            self.path, {**RULE, "enter_threshold": 9000, "expected_revision": 1}, format="json",
        ).status_code, 400)
        disabled = self.client.put(
            self.path, {**RULE, "enabled": False, "expected_revision": 1}, format="json",
        )
        self.assertEqual(disabled.status_code, 200)
        self.assertEqual(disabled.data["rule"]["revision"], 2)
        self.assertFalse(disabled.data["rule"]["enabled"])

    def test_sustained_windows_hysteresis_replay_scope_and_sparse_samples(self):
        rule = configured(self.client, self.path)
        base = start_after_now()
        first = window(rule, base, 8100)
        self.assertIsNone(observe(rule, first))
        self.assertIsNone(observe(rule, first))
        self.assertIsNone(observe(rule, replace(first, destination_id=uuid4())))
        self.assertIsNone(observe(rule, window(rule, base + timedelta(minutes=1), 9500), delay=180))
        state = IncidentAlertState.objects.get(rule=rule)
        self.assertEqual(state.open_streak, 1)
        second = window(rule, base + timedelta(minutes=1), 8100)
        opened = observe(rule, second)
        self.assertEqual(opened.phase, "opened")
        self.assertEqual(opened.generation, 1)
        self.assertIsNone(observe(rule, second))
        for index, value, samples in ((2, 100, 1), (3, 2900, 10), (4, 4500, 10),
                                      (5, 2900, 10)):
            self.assertIsNone(observe(rule, window(rule, base + timedelta(minutes=index),
                                                   value, samples)))
        closed = observe(rule, window(rule, base + timedelta(minutes=6), 2900))
        self.assertEqual((closed.generation, closed.phase), (1, "closed"))
        # A missing whole observation window cannot count as consecutive evidence.
        self.assertIsNone(observe(rule, window(rule, base + timedelta(minutes=8), 9000)))
        self.assertIsNone(observe(rule, window(rule, base + timedelta(minutes=10), 9000)))
        reopened = observe(rule, window(rule, base + timedelta(minutes=11), 9000))
        self.assertEqual((reopened.generation, reopened.phase), (2, "opened"))
        self.assertEqual(IncidentAlertOccurrence.objects.count(), 3)
        self.assertFalse(FailureAlertOutbox.objects.exists())
        self.assertFalse(RecoveryAlertOutbox.objects.exists())
        self.assertFalse(AlertChannelDelivery.objects.exists())
        self.assertFalse(FailureAlertRateWindow.objects.exists())

    def test_database_cascade_preserves_legacy_destination_delete(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL legacy writer compatibility")
        rule = configured(self.client, self.path)
        base = start_after_now()
        self.assertIsNone(observe(rule, window(rule, base, 9000)))
        self.assertIsNotNone(observe(rule, window(rule, base + timedelta(minutes=1), 9000)))
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM webhooks_endpoint WHERE id=%s", [self.endpoint.pk])
        self.assertFalse(IncidentAlertRule.objects.filter(pk=rule.pk).exists())
        self.assertFalse(IncidentAlertState.objects.filter(rule_id=rule.pk).exists())
        self.assertFalse(IncidentAlertOccurrence.objects.filter(rule_id=rule.pk).exists())

    def test_new_orm_owner_project_destination_erase_all_incident_rows(self):
        for parent in ("owner", "project", "destination"):
            with self.subTest(parent=parent):
                client, project, destination, membership, path = fixture("erase-" + parent)
                rule = configured(client, path)
                base = start_after_now()
                self.assertIsNone(observe(rule, window(rule, base, 9000)))
                self.assertIsNotNone(observe(rule, window(rule, base + timedelta(minutes=1), 9000)))
                if parent == "owner":
                    purge_django(membership.user, [project.account_id], [project.pk])
                elif parent == "project":
                    # Normal project deletion deactivates, preserving protected
                    # endpoints and history. It must immediately stop evaluation.
                    response = client.delete(
                        f"/control/v2/projects/{project.pk}/",
                        {"confirmation_name": project.name}, format="json",
                    )
                    self.assertEqual(response.status_code, 204, response.data)
                    self.assertIsNone(observe(
                        rule, window(rule, base + timedelta(minutes=2), 9000),
                    ))
                    self.assertEqual(IncidentAlertOccurrence.objects.filter(rule=rule).count(), 1)
                    # Hard erasure follows the existing account purge order:
                    # dependent endpoints first, then the protected project.
                    destination.delete()
                    project.delete()
                else:
                    destination.delete()
                self.assertFalse(IncidentAlertRule.objects.filter(pk=rule.pk).exists())
                self.assertFalse(IncidentAlertState.objects.filter(rule_id=rule.pk).exists())
                self.assertFalse(IncidentAlertOccurrence.objects.filter(rule_id=rule.pk).exists())

    def test_database_cascade_preserves_legacy_owner_delete(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL legacy writer compatibility")
        rule = configured(self.client, self.path)
        base = start_after_now()
        self.assertIsNone(observe(rule, window(rule, base, 9000)))
        self.assertIsNotNone(observe(rule, window(rule, base + timedelta(minutes=1), 9000)))
        owner_id = rule.owner_id
        # Model the existing collector before the incident models were added.
        FailureAlertPreference.objects.filter(owner_id=owner_id).delete()
        ControlToken.objects.filter(user_id=owner_id).delete()
        UserMFA.objects.filter(user_id=owner_id).delete()
        AccountMembership.objects.filter(user_id=owner_id).delete()
        with connection.cursor() as cursor:
            table = connection.ops.quote_name(get_user_model()._meta.db_table)
            cursor.execute(f"DELETE FROM {table} WHERE id=%s", [owner_id])
        self.assertFalse(IncidentAlertRule.objects.filter(pk=rule.pk).exists())
        self.assertFalse(IncidentAlertState.objects.filter(rule_id=rule.pk).exists())
        self.assertFalse(IncidentAlertOccurrence.objects.filter(rule_id=rule.pk).exists())

    def test_preference_channel_change_cannot_claim_false_recovery(self):
        rule = configured(self.client, self.path)
        base = start_after_now()
        self.assertIsNone(observe(rule, window(rule, base, 9000)))
        first_open = observe(rule, window(rule, base + timedelta(minutes=1), 9000))
        self.assertEqual(first_open.phase, "opened")
        self.assertEqual(first_open.authority_stamp,
                         IncidentAlertState.objects.get(rule=rule).authority_stamp)
        ProjectAlertChannelMode.objects.create(project=self.project)
        self.assertIsNone(observe(rule, window(rule, base + timedelta(minutes=2), 100)))
        state = IncidentAlertState.objects.get(rule=rule)
        self.assertFalse(state.active)
        self.assertEqual(IncidentAlertOccurrence.objects.count(), 1)
        ProjectAlertChannel.objects.create(project=self.project, owner=rule.owner,
                                           kind="email", enabled=True)
        self.assertIsNone(observe(rule, window(rule, base + timedelta(minutes=3), 9000)))
        # New channel authority cannot replay earlier observation windows.
        self.assertIsNone(observe(rule, window(rule, base + timedelta(minutes=4), 9000)))
        self.assertIsNone(observe(rule, window(rule, base + timedelta(minutes=5), 9000)))
        fresh = observe(rule, window(rule, base + timedelta(minutes=6), 9000))
        self.assertEqual((fresh.generation, fresh.phase), (2, "opened"))
        self.assertNotEqual(first_open.authority_stamp, fresh.authority_stamp)
        self.assertFalse(FailureAlertOutbox.objects.exists())


@pytest.mark.django_db(transaction=True)
def test_concurrent_confirmed_window_has_one_durable_occurrence():
    if connection.vendor != "postgresql":
        pytest.skip("Real PostgreSQL row locks required")
    client, _, _, _, path = fixture()
    rule = configured(client, path)
    base = start_after_now()
    assert observe(rule, window(rule, base, 9000)) is None
    second = window(rule, base + timedelta(minutes=1), 9000)
    barrier = Barrier(2)
    def submit():
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            return observe(rule, second)
        finally:
            close_old_connections()
    with ThreadPoolExecutor(max_workers=2) as workers:
        left, right = [workers.submit(submit) for _ in range(2)]
        results = [left.result(timeout=15), right.result(timeout=15)]
    assert sum(result is not None for result in results) == 1
    assert IncidentAlertOccurrence.objects.filter(rule=rule).count() == 1
    assert FailureAlertOutbox.objects.count() == 0


def test_quota_crossings_exact_fresh_settled_period_and_no_rebroadcast():
    now = timezone.now()
    period = GrantPeriod(uuid4(), uuid4(), now-timedelta(days=1), now+timedelta(days=1))
    state = QuotaCrossingState(period)
    observation = SettledGrantObservation(period, 10000, 7500, now-timedelta(seconds=10), True)
    def check(current, value):
        return quota_crossings(current, value, thresholds=(75, 90, 100),
                               now=now, max_age_seconds=60)
    for bad in (
        replace(observation, complete=False), replace(observation, limit=0),
        replace(observation, observed_at=now-timedelta(seconds=90)),
        replace(observation, scope=replace(period, grant_id=uuid4())),
        replace(observation, scope=replace(period, workspace_id=uuid4())),
    ):
        assert check(state, bad) == (state, ())
    state, crossed = check(state, observation)
    assert crossed == (75,)
    assert check(state, observation) == (state, ())
    # Verified replenishment can lower the percentage, never reenables a threshold.
    state, crossed = check(
        state, replace(observation, limit=20000, observed_at=now-timedelta(seconds=5)),
    )
    assert crossed == ()
    state, crossed = check(
        state, replace(observation, limit=20000, net_spent=20000, observed_at=now),
    )
    assert crossed == (90, 100)
    assert state.notified == frozenset({75, 90, 100})
