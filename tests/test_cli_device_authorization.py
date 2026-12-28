"""Device login must never issue authority outside the approved workspace."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from time import monotonic, sleep

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import close_old_connections, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import (
    CLI_DEVICE_TOKEN_NAME,
    CLI_DEVICE_TOKEN_PURPOSE,
    AccountMembership,
    CLIDeviceGrant,
    ControlToken,
    UserMFA,
)
from apps.security.cli_device_api import _digest
from apps.webhooks.models import Account, Project

BASE = "/control/v2/auth/cli/device/"


class DeviceFixture:
    def setUp(self):
        cache.clear()
        self.anon = APIClient()
        self.user = get_user_model().objects.create_user(
            username="cli-owner", email="cli-owner@example.test"
        )
        self.own = Account.objects.create(name="One", slug="device-own")
        self.other = Account.objects.create(name="Two", slug="device-other")
        self.membership = AccountMembership.objects.create(
            user=self.user, account=self.own, role="owner"
        )
        AccountMembership.objects.create(user=self.user, account=self.other, role="admin")
        self.project = Project.objects.create(account=self.own, name="Own", slug="own")
        self.other_project = Project.objects.create(account=self.other, name="Other", slug="other")
        UserMFA.objects.create(
            user=self.user, encrypted_secret="fixture", confirmed_at=timezone.now()
        )
        self.session, self.browser_raw = ControlToken.issue(
            user=self.user,
            name="Dashboard session",
            mfa_verified=True,
            login_method=ControlToken.LoginMethod.EMAIL_CODE,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.browser = self.client_for(self.browser_raw)

    def tearDown(self):
        cache.clear()
        super().tearDown()

    def client_for(self, raw):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        return client

    def start(self):
        response = self.anon.post(BASE + "start/", {}, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def inspect(self, challenge):
        response = self.browser.post(
            BASE + "inspect/", {"user_code": challenge["user_code"]}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def decide(self, challenge, workspace=None):
        response = self.browser.post(
            BASE + "decide/",
            {
                "user_code": challenge["user_code"],
                "decision": "approve",
                "workspace_id": str(workspace or self.own.pk),
            },
            format="json",
        )
        self.assertEqual(response.status_code, 204, response.data)

    def ready_poll(self, challenge):
        CLIDeviceGrant.objects.filter(device_digest=_digest(challenge["device_code"])).update(
            next_poll_at=timezone.now() - timedelta(seconds=1),
        )

    def poll(self, challenge):
        return self.anon.post(
            BASE + "poll/", {"device_code": challenge["device_code"]}, format="json"
        )

    def authorize(self):
        challenge = self.start()
        self.inspect(challenge)
        self.decide(challenge)
        self.ready_poll(challenge)
        issued = self.poll(challenge)
        self.assertEqual(issued.status_code, 200, issued.data)
        return challenge, issued.data


@override_settings(HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride-dev.quarjoba.workers.dev")
class CLIDeviceAuthorizationTests(DeviceFixture, TestCase):
    def test_no_raw_code_in_database_or_browser_and_one_time_exchange(self):
        challenge = self.start()
        grant = CLIDeviceGrant.objects.get(device_digest=_digest(challenge["device_code"]))
        self.assertNotIn(challenge["device_code"], str(grant.__dict__))
        self.assertNotIn(challenge["user_code"], str(grant.__dict__))
        self.assertEqual(
            challenge["verification_uri"],
            "https://hookstride-dev.quarjoba.workers.dev/cli/authorize",
        )
        self.assertEqual(challenge["expires_in"], 600)
        self.assertEqual(self.poll(challenge).data, {"error": "slow_down", "interval": 10})
        self.ready_poll(challenge)
        self.assertEqual(self.poll(challenge).data, {"error": "authorization_pending"})
        info = self.inspect(challenge)
        self.assertEqual(
            {w["id"] for w in info["workspaces"]}, {str(self.own.pk), str(self.other.pk)}
        )
        self.assertNotIn("device_code", info)
        self.assertNotIn("token", info)
        self.decide(challenge)
        self.ready_poll(challenge)
        issued = self.poll(challenge)
        self.assertEqual(issued.status_code, 200)
        self.assertIn("no-store", issued["Cache-Control"])
        self.assertEqual(issued.data["workspace_id"], str(self.own.pk))
        token = ControlToken.objects.get(name=CLI_DEVICE_TOKEN_NAME)
        self.assertTrue(token.matches(issued.data["token"]))
        self.assertLessEqual(token.expires_at, timezone.now() + timedelta(hours=8))
        self.assertNotIn(issued.data["token"], str(token.__dict__))
        replay = self.poll(challenge)
        self.assertEqual(replay.data, {"error": "invalid_grant"})
        self.assertEqual(ControlToken.objects.filter(name=CLI_DEVICE_TOKEN_NAME).count(), 1)

    def test_browser_session_binding_and_fresh_mfa_no_legacy_token_approval(self):
        challenge = self.start()
        _, legacy_raw = ControlToken.issue(
            user=self.user,
            name="Management API access",
            mfa_verified=True,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        denied = self.client_for(legacy_raw).post(
            BASE + "inspect/", {"user_code": challenge["user_code"]}, format="json"
        )
        self.assertEqual(denied.status_code, 403)
        self.inspect(challenge)
        _, second = ControlToken.issue(
            user=self.user,
            name="Dashboard session",
            mfa_verified=True,
            login_method=ControlToken.LoginMethod.GOOGLE,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        denied = self.client_for(second).post(
            BASE + "decide/",
            {
                "user_code": challenge["user_code"],
                "decision": "approve",
                "workspace_id": str(self.own.pk),
            },
            format="json",
        )
        self.assertEqual(denied.status_code, 403)
        self.session.mfa_verified_at = timezone.now() - timedelta(minutes=21)
        self.session.save(update_fields=["mfa_verified_at"])
        self.assertEqual(
            self.browser.post(
                BASE + "inspect/",
                {
                    "user_code": challenge["user_code"],
                },
                format="json",
            ).status_code,
            403,
        )

    def test_selected_workspace_scope_and_default_deny(self):
        _, issued = self.authorize()
        cli = self.client_for(issued["token"])
        result = cli.get("/control/v2/projects/")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual([r["id"] for r in result.data], [str(self.project.pk)])
        self.assertEqual(cli.get(f"/control/v2/projects/{self.project.pk}/").status_code, 200)
        self.assertEqual(cli.get(f"/control/v2/projects/{self.other_project.pk}/").status_code, 403)
        self.assertEqual(
            cli.get("/control/v2/projects/", {"environment": "testing"}).status_code, 403
        )
        self.assertEqual(
            cli.post(
                "/control/v2/projects/",
                {
                    "account_id": str(self.other.pk),
                    "name": "Other unauthorized",
                },
                format="json",
            ).status_code,
            403,
        )
        me = cli.get("/control/v2/me/")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(len(me.data["memberships"]), 1)
        for url in (
            "/control/v2/security/management-token/",
            "/control/v2/auth/cli/device/inspect/",
            f"/control/v2/workspaces/{self.own.pk}/team/",
            f"/control/v2/projects/{self.project.pk}/billing/checkout/",
            f"/control/v2/projects/{self.project.pk}/billing/workspace-downgrade/",
            f"/control/v2/projects/{self.project.pk}/api-keys/",
        ):
            with self.subTest(url=url):
                self.assertEqual(cli.post(url, {}, format="json").status_code, 403)
        self.assertEqual(
            cli.delete(
                f"/control/v2/projects/{self.project.pk}/billing/workspace-team-renewal/",
            ).status_code,
            403,
        )
        self.assertEqual(
            cli.get(
                "/control/v2/support/project-actions/",
                {
                    "project_id": str(self.other_project.pk),
                },
            ).status_code,
            403,
        )
        self.assertEqual(
            cli.post(
                "/control/v2/support/project-actions/preview/",
                {
                    "project_id": str(self.project.pk),
                    "action": "team.invite",
                    "payload": {},
                },
                format="json",
            ).status_code,
            403,
        )
        self.assertEqual(
            cli.post(
                "/control/v2/support/project-actions/preview/",
                {
                    "project_id": None,
                    "action": "project.create",
                    "payload": {"account_id": str(self.other.pk)},
                },
                format="json",
            ).status_code,
            403,
        )

    def test_selected_role_promotion_after_inspection_requires_new_challenge(self):
        AccountMembership.objects.filter(pk=self.membership.pk).update(role="developer")
        challenge = self.start()
        info = self.inspect(challenge)
        self.assertEqual(
            next(w["role"] for w in info["workspaces"] if w["id"] == str(self.own.pk)), "developer"
        )
        AccountMembership.objects.filter(pk=self.membership.pk).update(role="owner")
        result = self.browser.post(
            BASE + "decide/",
            {
                "user_code": challenge["user_code"],
                "decision": "approve",
                "workspace_id": str(self.own.pk),
            },
            format="json",
        )
        self.assertEqual(result.status_code, 403)
        self.assertEqual(
            self.browser.post(
                BASE + "inspect/",
                {
                    "user_code": challenge["user_code"],
                },
                format="json",
            ).status_code,
            403,
        )
        self.ready_poll(challenge)
        self.assertEqual(self.poll(challenge).data, {"error": "authorization_pending"})
        self.assertEqual(ControlToken.objects.filter(purpose=CLI_DEVICE_TOKEN_PURPOSE).count(), 0)

    def test_initial_delivery_key_opt_in_denied_before_create(self):
        _, issued = self.authorize()
        cli = self.client_for(issued["token"])
        before = Project.objects.count()
        response = cli.post(
            "/control/v2/projects/",
            {
                "account_id": str(self.own.pk),
                "name": "Rejected",
                "slug": "rejected",
            },
            format="json",
            HTTP_X_HOOKSTRIDE_INITIAL_KEY="1",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Project.objects.count(), before)

    def test_legacy_same_display_name_unchanged_and_missing_grant_denied(self):
        _, legacy_raw = ControlToken.issue(
            user=self.user,
            name=CLI_DEVICE_TOKEN_NAME,
            mfa_verified=True,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.assertEqual(self.client_for(legacy_raw).get("/control/v2/projects/").status_code, 200)
        _, issued = self.authorize()
        CLIDeviceGrant.objects.filter(token__purpose=CLI_DEVICE_TOKEN_PURPOSE).delete()
        self.assertEqual(
            self.client_for(issued["token"]).get("/control/v2/projects/").status_code, 401
        )

    def test_denial_expiry_and_revocation(self):
        challenge = self.start()
        self.inspect(challenge)
        denial = self.browser.post(
            BASE + "decide/",
            {
                "user_code": challenge["user_code"],
                "decision": "deny",
            },
            format="json",
        )
        self.assertEqual(denial.status_code, 204)
        self.assertEqual(self.poll(challenge).data, {"error": "access_denied"})
        expired = self.start()
        CLIDeviceGrant.objects.filter(device_digest=_digest(expired["device_code"])).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(self.poll(expired).data, {"error": "expired_token"})
        _, issued = self.authorize()
        cli = self.client_for(issued["token"])
        self.assertEqual(cli.post("/control/v2/auth/logout/", {}, format="json").status_code, 204)
        self.assertEqual(cli.get("/control/v2/projects/").status_code, 401)

    def test_membership_restoration_never_resurrects_token(self):
        _, issued = self.authorize()
        cli = self.client_for(issued["token"])
        AccountMembership.objects.filter(pk=self.membership.pk).update(role="viewer")
        AccountMembership.objects.filter(pk=self.membership.pk).update(role="owner")
        self.assertEqual(cli.get("/control/v2/projects/").status_code, 401)
        self.assertIsNotNone(
            CLIDeviceGrant.objects.get(token__name=CLI_DEVICE_TOKEN_NAME).denied_at
        )

    def test_workspace_and_user_restoration_never_resurrect_token(self):
        _, issued = self.authorize()
        cli = self.client_for(issued["token"])
        Account.objects.filter(pk=self.own.pk).update(is_active=False)
        Account.objects.filter(pk=self.own.pk).update(is_active=True)
        self.assertEqual(cli.get("/control/v2/projects/").status_code, 401)
        _, second = self.authorize()
        get_user_model().objects.filter(pk=self.user.pk).update(is_active=False)
        get_user_model().objects.filter(pk=self.user.pk).update(is_active=True)
        self.assertEqual(
            self.client_for(second["token"]).get("/control/v2/projects/").status_code, 401
        )

    def test_owner_can_revoke_cli_from_dashboard_session_list(self):
        _, issued = self.authorize()
        data = self.browser.get("/control/v2/security/sessions/").data
        rows = [row for row in data["sessions"] if row["device"] == "Hookstride CLI"]
        self.assertEqual(len(rows), 1)
        self.assertNotIn(issued["token"], str(data))
        result = self.browser.post(
            f"/control/v2/security/sessions/{rows[0]['id']}/revoke/", {}, format="json"
        )
        self.assertEqual(result.status_code, 204, result.data)
        self.assertEqual(
            self.client_for(issued["token"]).get("/control/v2/projects/").status_code, 401
        )


@override_settings(HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride-dev.quarjoba.workers.dev")
class CLIDeviceConcurrentExchangeTests(DeviceFixture, TransactionTestCase):
    def test_postgresql_concurrent_poll_issues_exactly_one_token(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires actual PostgreSQL row locks")
        challenge = self.start()
        self.inspect(challenge)
        self.decide(challenge)
        self.ready_poll(challenge)
        barrier = Barrier(2)

        def exchange():
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                return APIClient().post(
                    BASE + "poll/",
                    {
                        "device_code": challenge["device_code"],
                    },
                    format="json",
                )
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as workers:
            responses = list(workers.map(lambda _: exchange(), range(2)))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 400])
        self.assertEqual(ControlToken.objects.filter(name=CLI_DEVICE_TOKEN_NAME).count(), 1)
        self.assertEqual(
            next(r.data for r in responses if r.status_code == 400), {"error": "invalid_grant"}
        )

    def test_postgresql_concurrent_approval_binds_one_workspace(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires actual PostgreSQL row locks")
        challenge = self.start()
        self.inspect(challenge)
        barrier = Barrier(2)

        def approve(workspace):
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                return self.client_for(self.browser_raw).post(
                    BASE + "decide/",
                    {
                        "user_code": challenge["user_code"],
                        "decision": "approve",
                        "workspace_id": str(workspace),
                    },
                    format="json",
                )
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as workers:
            responses = list(workers.map(approve, [self.own.pk, self.other.pk]))
        self.assertEqual(sorted(r.status_code for r in responses), [204, 403])
        self.ready_poll(challenge)
        issued = self.poll(challenge)
        self.assertEqual(issued.status_code, 200)
        approved = CLIDeviceGrant.objects.get(device_digest=_digest(challenge["device_code"]))
        self.assertEqual(issued.data["workspace_id"], str(approved.workspace_id))
        self.assertEqual(ControlToken.objects.filter(name=CLI_DEVICE_TOKEN_NAME).count(), 1)

    def test_postgresql_restricted_role_temp_shadow_cannot_skip_fence(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL schema search-path semantics")
        _, issued = self.authorize()
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("CREATE ROLE hookstride_cli_fence_fixture NOLOGIN")
                cursor.execute("GRANT USAGE ON SCHEMA public TO hookstride_cli_fence_fixture")
                cursor.execute(
                    "GRANT SELECT, UPDATE ON public.controlplane_accountmembership, "
                    "public.controlplane_clidevicegrant, public.security_workspacesamlbinding "
                    "TO hookstride_cli_fence_fixture"
                )
                cursor.execute("SET LOCAL ROLE hookstride_cli_fence_fixture")
                cursor.execute(
                    "CREATE TEMP TABLE controlplane_clidevicegrant "
                    "(membership_id uuid, denied_at timestamptz)"
                )
                cursor.execute("SET LOCAL search_path TO pg_temp, public")
                cursor.execute(
                    "UPDATE public.controlplane_accountmembership "
                    "SET role = 'viewer' WHERE id = %s",
                    [self.membership.pk],
                )
                cursor.execute("SELECT count(*) FROM pg_temp.controlplane_clidevicegrant")
                self.assertEqual(cursor.fetchone()[0], 0)
                cursor.execute(
                    "SELECT denied_at IS NOT NULL FROM public.controlplane_clidevicegrant "
                    "WHERE membership_id = %s",
                    [self.membership.pk],
                )
                self.assertEqual(cursor.fetchone(), (True,))
                # PostgreSQL still implicitly searches pg_temp before public.
                # Remove the deliberately malicious shadow before the ORM
                # performs its ordinary qualified-scope authorization check.
                cursor.execute("DROP TABLE pg_temp.controlplane_clidevicegrant")
                cursor.execute("RESET ROLE")
                cursor.execute("SET LOCAL search_path TO public")
            self.assertEqual(
                self.client_for(issued["token"]).get("/control/v2/projects/").status_code, 401
            )
            transaction.set_rollback(True)

    def test_postgresql_concurrent_revocation_or_demotion_blocks_exchange(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires actual PostgreSQL row locks")
        for kind in ("browser_revoke", "membership_demotion"):
            with self.subTest(kind=kind):
                challenge = self.start()
                self.inspect(challenge)
                self.decide(challenge)
                self.ready_poll(challenge)
                locked, finish = Event(), Event()

                def change_authority(kind=kind, locked=locked, finish=finish):
                    close_old_connections()
                    try:
                        with transaction.atomic():
                            if kind == "browser_revoke":
                                row = ControlToken.objects.select_for_update().get(
                                    pk=self.session.pk
                                )
                            else:
                                row = AccountMembership.objects.select_for_update().get(
                                    pk=self.membership.pk
                                )
                            locked.set()
                            if not finish.wait(timeout=10):
                                raise AssertionError(
                                    "Exchange did not fail closed on the held lock"
                                )
                            if kind == "browser_revoke":
                                row.revoke()
                            else:
                                row.role = "viewer"
                                row.save(update_fields=["role"])
                    finally:
                        close_old_connections()

                with ThreadPoolExecutor(max_workers=1) as workers:
                    change = workers.submit(change_authority)
                    try:
                        self.assertTrue(locked.wait(timeout=5))
                        response = self.poll(challenge)
                        self.assertEqual(response.data, {"error": "access_denied"})
                    finally:
                        finish.set()
                    change.result(timeout=10)
                self.assertEqual(
                    ControlToken.objects.filter(purpose=CLI_DEVICE_TOKEN_PURPOSE).count(), 0
                )
                self.assertEqual(self.poll(challenge).data, {"error": "access_denied"})
                # New independently authenticated browser session for next case.
                if kind == "browser_revoke":
                    self.session, self.browser_raw = ControlToken.issue(
                        user=self.user,
                        name="Dashboard session",
                        mfa_verified=True,
                        login_method=ControlToken.LoginMethod.EMAIL_CODE,
                        expires_at=timezone.now() + timedelta(hours=1),
                    )
                    self.browser = self.client_for(self.browser_raw)


class CLIDeviceLegacyWriterBridgeTests(TransactionTestCase):
    """The old production model must keep issuing legacy credentials during rollout."""

    def test_postgresql_atomic_schema_group_keeps_concurrent_old_writers_compatible(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires native transactional PostgreSQL DDL")
        previous = ("controlplane", "0017_projectsubscription_security_entitlement_epoch")
        latest = ("controlplane", "0021_clidevice_legacy_writer_default")
        old_model = (
            MigrationExecutor(connection)
            .loader.project_state([("controlplane", "0013_account_email_change")])
            .apps.get_model("controlplane", "ControlToken")
        )
        user = get_user_model().objects.create_user(
            username="legacy-cli-writer-fixture",
            email="legacy-cli-writer@example.test",
        )
        started = Event()
        worker_pid = []

        def insert_legacy():
            close_old_connections()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    worker_pid.append(cursor.fetchone()[0])
                started.set()
                # Historical model deliberately omits both new purpose and
                # login_method. This is the old writer's actual INSERT shape.
                token = old_model.objects.create(
                    user_id=user.pk,
                    name="Dashboard session",
                    prefix="a" * 16,
                    token_hash="b" * 64,
                    last_four="bbbb",
                    expires_at=timezone.now() + timedelta(hours=1),
                )
                return token.pk
            finally:
                close_old_connections()

        try:
            MigrationExecutor(connection).migrate([previous])
            with ThreadPoolExecutor(max_workers=1) as workers:
                with transaction.atomic():
                    # The three device migrations must become visible together,
                    # not one at a time while legacy production is serving.
                    MigrationExecutor(connection).migrate([latest])
                    future = workers.submit(insert_legacy)
                    self.assertTrue(started.wait(timeout=5))
                    blocked = False
                    deadline = monotonic() + 5
                    while monotonic() < deadline:
                        with connection.cursor() as cursor:
                            cursor.execute(
                                "SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))",
                                [worker_pid[0]],
                            )
                            blocked = cursor.fetchone()[0]
                        if blocked:
                            break
                        sleep(0.05)
                    self.assertTrue(blocked, "Legacy writer must wait for the atomic DDL boundary")
                # Once the group commits the old INSERT succeeds automatically.
                token_id = future.result(timeout=10)
            token = ControlToken.objects.get(pk=token_id)
            self.assertEqual(token.purpose, "")
            self.assertIsNone(token.login_method)
            self.assertFalse(CLIDeviceGrant.objects.filter(token=token).exists())
            device, _ = ControlToken.issue(
                user=user,
                name=CLI_DEVICE_TOKEN_NAME,
                purpose=CLI_DEVICE_TOKEN_PURPOSE,
                expires_at=timezone.now() + timedelta(hours=1),
                mfa_verified=True,
            )
            self.assertEqual(device.purpose, CLI_DEVICE_TOKEN_PURPOSE)
        finally:
            # Restore the test database migration state even on assertion failure.
            MigrationExecutor(connection).migrate([latest])
