import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import close_old_connections, connection, transaction
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator
from rest_framework.test import APIClient

from apps.alerts.incident_rules import (
    VerifiedIncidentWindow,
    evaluate_verified_window,
    locked_scope,
)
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
from apps.security.models import (
    WorkspaceSAMLBinding,
    WorkspaceSAMLConfiguration,
    WorkspaceSAMLSession,
)
from apps.security.saml_identity import subject_digest
from apps.security.saml_login import _issue_scoped_token
from apps.webhooks.models import Account, Endpoint, Project
from config.control_urls import control_urlpatterns
from tests.enterprise_fixtures import enterprise_contract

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
        cache.clear()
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
        for invalid in (
            {"enter_threshold": True}, {"enter_threshold": 10001}, {"exit_threshold": 8000},
            {"window_seconds": 61}, {"min_samples": 0}, {"open_windows": 1},
            {"close_windows": 25}, {"unexpected": "field"},
        ):
            self.assertEqual(self.client.put(
                self.path, {**RULE, **invalid, "expected_revision": 0}, format="json",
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

    def test_expiry_after_scope_lock_cannot_replace_or_disable(self):
        rule = configured(self.client, self.path)
        token = ControlToken.objects.get(user=self.member.user)
        initial = IncidentAlertState.objects.get(rule=rule)

        def scope_then_expire(*args):
            scope = locked_scope(*args)
            ControlToken.objects.filter(pk=token.pk).update(expires_at=timezone.now())
            return scope

        for mutation in ({"enter_threshold": 9000}, {"enabled": False}):
            with self.subTest(mutation=mutation), patch(
                "apps.alerts.incident_api.locked_scope", side_effect=scope_then_expire,
            ):
                response = self.client.put(
                    self.path, {**RULE, **mutation, "expected_revision": 1}, format="json",
                )
                self.assertIn(response.status_code, (401, 403))
            rule.refresh_from_db()
            self.assertEqual(rule.revision, 1)
            self.assertTrue(rule.enabled)
            self.assertEqual(rule.enter_threshold, RULE["enter_threshold"])
            self.assertEqual(IncidentAlertState.objects.get(rule=rule).authority_stamp,
                             initial.authority_stamp)

    def test_saml_scope_and_proof_revocation_after_authentication(self):
        owner = self.member.user
        config = WorkspaceSAMLConfiguration.objects.create(
            account=self.project.account,
            enterprise_contract=enterprise_contract(self.project.account),
            certificate_expires_at=timezone.now()+timedelta(hours=1),
        )
        binding = WorkspaceSAMLBinding.objects.create(
            membership=self.member, configuration=config,
            configuration_revision=config.revision, trust_updated_at=config.updated_at,
            subject_digest=subject_digest("synthetic-incident-member"),
            membership_updated_at=self.member.updated_at,
        )
        token = _issue_scoped_token(binding, None)["token"]
        saml_client = APIClient()
        saml_client.credentials(HTTP_AUTHORIZATION="Bearer "+token)
        rule = configured(saml_client, self.path)
        _, foreign, dest, _, _ = fixture("foreign-saml-incident")
        AccountMembership.objects.create(account=foreign.account, user=owner, role="owner")
        foreign_path = self.path.replace(str(self.project.pk), str(foreign.pk)).replace(
            str(self.endpoint.pk), str(dest.pk),
        )
        self.assertEqual(saml_client.put(
            foreign_path, {**RULE, "expected_revision": 0}, format="json",
        ).status_code, 403)

        def scope_then_revoke(*args):
            scope = locked_scope(*args)
            WorkspaceSAMLSession.objects.filter(binding=binding).delete()
            return scope

        with patch("apps.alerts.incident_api.locked_scope", side_effect=scope_then_revoke):
            response = saml_client.put(
                self.path, {**RULE, "enabled": False, "expected_revision": 1}, format="json",
            )
        self.assertIn(response.status_code, (401, 403))
        rule.refresh_from_db()
        self.assertEqual(rule.revision, 1)
        self.assertTrue(rule.enabled)

    def _change_verified_email(self, email):
        url = "/control/v2/account/email-change/"
        with (
            patch("apps.security.email_change_api.secrets.randbelow", return_value=123456),
            patch("apps.security.email_change_api._mail"),
            patch("apps.security.email_change_api._notify_previous_email"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            started = self.client.post(url, {"email": email}, format="json", secure=True)
            self.assertEqual(started.status_code, 202, started.data)
            confirmed = self.client.post(
                url+"confirm/", {"challenge": started.data["challenge"], "code": "123456"},
                format="json", secure=True,
            )
            self.assertEqual(confirmed.status_code, 200, confirmed.data)

    def test_verified_recipient_change_resets_streak_and_active_incident(self):
        rule = configured(self.client, self.path)
        original_email = self.member.user.email
        original = IncidentAlertState.objects.get(rule=rule).authority_stamp
        base = start_after_now()
        self.assertIsNone(observe(rule, window(rule, base, 9000)))
        self.assertEqual(IncidentAlertState.objects.get(rule=rule).open_streak, 1)
        self._change_verified_email("new-incident-recipient@example.test")
        self.assertIsNone(observe(rule, window(rule, base+timedelta(minutes=1), 9000)))
        state = IncidentAlertState.objects.get(rule=rule)
        self.assertNotEqual(state.authority_stamp, original)
        self.assertEqual(state.open_streak, 0)
        self.assertFalse(IncidentAlertOccurrence.objects.exists())
        for minute in (2, 3):
            self.assertIsNone(observe(rule, window(rule, base+timedelta(minutes=minute), 9000)))
        opened = observe(rule, window(rule, base+timedelta(minutes=4), 9000))
        self.assertEqual(opened.phase, "opened")
        self._change_verified_email(original_email)
        self.assertIsNone(observe(rule, window(rule, base+timedelta(minutes=5), 100)))
        state = IncidentAlertState.objects.get(rule=rule)
        self.assertFalse(state.active)
        self.assertEqual(state.close_streak, 0)
        self.assertNotEqual(state.authority_stamp, opened.authority_stamp)
        self.assertNotEqual(state.authority_stamp, original)
        self.assertEqual(IncidentAlertOccurrence.objects.count(), 1)

    def test_verified_recipient_change_and_revert_cannot_reuse_unobserved_streak(self):
        rule = configured(self.client, self.path)
        original_email = self.member.user.email
        original_stamp = IncidentAlertState.objects.get(rule=rule).authority_stamp
        base = start_after_now()
        self.assertIsNone(observe(rule, window(rule, base, 9000)))
        self._change_verified_email("intermediate-recipient@example.test")
        self._change_verified_email(original_email)
        self.assertIsNone(observe(rule, window(rule, base+timedelta(minutes=1), 9000)))
        state = IncidentAlertState.objects.get(rule=rule)
        self.assertNotEqual(state.authority_stamp, original_stamp)
        self.assertEqual(state.open_streak, 0)
        self.assertFalse(IncidentAlertOccurrence.objects.exists())
        self.assertFalse(FailureAlertOutbox.objects.exists())
        self.assertFalse(RecoveryAlertOutbox.objects.exists())
        self.assertFalse(AlertChannelDelivery.objects.exists())
        self.assertFalse(FailureAlertRateWindow.objects.exists())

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


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("mutation", ["create", "replace", "disable"])
def test_session_revoked_while_put_waits_for_actual_workspace_lock(mutation):
    if connection.vendor != "postgresql":
        pytest.skip("Real PostgreSQL workspace lock wait required.")
    client, project, _, member, path = fixture("revoked-incident-"+mutation)
    token = ControlToken.objects.get(user=member.user)
    prior_rule = None if mutation == "create" else configured(client, path)
    prior_state = None if prior_rule is None else IncidentAlertState.objects.values().get(
        rule=prior_rule,
    )
    _, other_raw = ControlToken.issue(
        user=member.user, name="Dashboard session", mfa_verified=True,
        expires_at=timezone.now()+timedelta(hours=1),
    )
    revoker = APIClient()
    revoker.credentials(HTTP_AUTHORIZATION="Bearer "+other_raw)
    body = {**RULE, "expected_revision": 0 if mutation == "create" else 1}
    if mutation == "replace":
        body["enter_threshold"] = 9000
    elif mutation == "disable":
        body["enabled"] = False
    pids = []

    def put():
        close_old_connections()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pids.append(cursor.fetchone()[0])
            return client.put(path, body, format="json")
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            Account.objects.select_for_update().get(pk=project.account_id)
            future = pool.submit(put)
            cutoff = time.monotonic()+5
            waiting = False
            while time.monotonic() < cutoff:
                if pids:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_stat_clear_snapshot()")
                        cursor.execute(
                            "SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s", pids,
                        )
                        waiting = cursor.fetchone() == ("Lock",)
                    if waiting:
                        break
                time.sleep(.02)
            assert waiting and not future.done()
            response = revoker.post(f"/control/v2/security/sessions/{token.pk}/revoke/")
            assert response.status_code == 204, response.data
        assert future.result(timeout=10).status_code in (401, 403)

    token.refresh_from_db()
    assert not token.is_active
    if prior_rule is None:
        assert not IncidentAlertRule.objects.exists()
        assert not IncidentAlertState.objects.exists()
    else:
        prior_rule.refresh_from_db()
        assert prior_rule.enabled and prior_rule.revision == 1
        assert prior_rule.enter_threshold == RULE["enter_threshold"]
        assert IncidentAlertState.objects.values().get(rule=prior_rule) == prior_state
    assert not IncidentAlertOccurrence.objects.exists()
    assert not FailureAlertOutbox.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_recipient_identity_lock_contention_defers_without_consuming_window():
    if connection.vendor != "postgresql":
        pytest.skip("Real PostgreSQL recipient user lock required.")
    client, _, _, member, path = fixture("busy-incident-recipient")
    rule = configured(client, path)
    base = start_after_now()
    assert observe(rule, window(rule, base, 9000)) is None
    initial_state = IncidentAlertState.objects.values().get(rule=rule)
    second = window(rule, base+timedelta(minutes=1), 9000)

    def evaluate():
        close_old_connections()
        try:
            return observe(rule, second)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=1) as pool, transaction.atomic():
        # The verified email-change path owns this same row lock. The
        # evaluator must not wait in inverse workspace -> user order.
        get_user_model().objects.select_for_update().get(pk=member.user_id)
        assert pool.submit(evaluate).result(timeout=5) is None
        assert IncidentAlertState.objects.values().get(rule=rule) == initial_state
    assert not IncidentAlertOccurrence.objects.exists()
    assert observe(rule, second).phase == "opened"
    assert IncidentAlertOccurrence.objects.filter(rule=rule).count() == 1
    assert not FailureAlertOutbox.objects.exists()
