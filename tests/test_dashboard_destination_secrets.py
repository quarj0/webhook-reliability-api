"""Current dashboard HTTP signing-secret operations and exact tenant scope."""

import hashlib
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA, WorkspaceAuditEvent
from apps.destinations.models import DestinationSecretChallenge
from apps.security.mfa import _encrypt, _totp
from apps.webhooks.models import Account, Endpoint, Project


class DashboardDestinationSecretsFixture:
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="dashboard-secret@example.invalid", email="dashboard-secret@example.invalid",
        )
        self.workspace = Account.objects.create(name="Secret fixture", slug="secret-fixture")
        self.foreign = Account.objects.create(name="Foreign fixture", slug="foreign-fixture")
        self.project = Project.objects.create(account=self.workspace, name="Main", slug="main")
        self.sibling = Project.objects.create(
            account=self.workspace, name="Sibling", slug="sibling",
        )
        self.foreign_project = Project.objects.create(
            account=self.foreign, name="Foreign", slug="foreign",
        )
        self.member = AccountMembership.objects.create(
            account=self.workspace, user=self.user, role=AccountMembership.Role.DEVELOPER,
        )
        AccountMembership.objects.create(
            account=self.foreign, user=self.user, role=AccountMembership.Role.DEVELOPER,
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.com/hooks",
        )
        self.sibling_endpoint = Endpoint.objects.create(
            project=self.sibling, name="Sibling", url="https://example.com/sibling",
        )
        self.foreign_endpoint = Endpoint.objects.create(
            project=self.foreign_project, name="Foreign", url="https://example.com/foreign",
        )
        self.mfa = UserMFA.objects.create(
            user=self.user, encrypted_secret="", enrollment_deferred=True,
        )
        self.client = APIClient()
        self.token = self.authenticate()

    def authenticate(
        self, *, name="Dashboard session", deferred=True, verified=False,
        login_method=ControlToken.LoginMethod.EMAIL_CODE,
    ):
        token, raw = ControlToken.issue(
            user=self.user, name=name, expires_at=timezone.now()+timedelta(hours=1),
            dashboard_without_mfa=deferred, mfa_verified=verified,
            login_method=login_method,
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        return token

    def path(self, action, *, project=None, endpoint=None):
        return (
            f"/control/v2/projects/{(project or self.project).pk}/"
            f"destinations/{(endpoint or self.endpoint).pk}/dashboard-{action}-secret/"
        )

    def rotate(self, revision=None):
        return self.client.post(self.path("rotate"),{
            "confirm":True,
            "expected_updated_at":(revision or self.endpoint.updated_at).isoformat(),
        },format="json",secure=True)


@override_settings(DASHBOARD_OPTIONAL_MFA=True)
class DashboardDestinationSecretsTests(DashboardDestinationSecretsFixture, TestCase):
    def test_explicit_reveal_copy_source_and_guarded_rotation(self):
        original=self.endpoint.signing_secret
        revision=self.endpoint.updated_at
        revealed=self.client.post(self.path("reveal"),{},format="json",secure=True)
        self.assertEqual(revealed.status_code,200,revealed.data)
        self.assertEqual(revealed.data,{"endpoint":str(self.endpoint.pk),"signing_secret":original})
        self.assertEqual(revealed["Cache-Control"],"private, no-store")
        self.assertEqual(self.client.get(self.path("reveal"),secure=True).status_code,405)
        unconfirmed = self.client.post(self.path("rotate"), {
            "confirm": "true", "expected_updated_at": revision.isoformat(),
        }, format="json", secure=True)
        self.assertEqual(unconfirmed.status_code, 400)
        with override_settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)):
            rotated = self.rotate(revision)
        self.assertEqual(rotated.status_code,200,rotated.data)
        self.assertEqual(rotated.data["projection_state"], "pending")
        self.assertNotIn("signing_secret",rotated.data)
        self.assertEqual(rotated["Cache-Control"],"private, no-store")
        self.endpoint.refresh_from_db()
        self.assertNotEqual(self.endpoint.signing_secret,original)
        current=self.endpoint.signing_secret
        replay=self.rotate(revision)
        self.assertEqual(replay.status_code,409,replay.data)
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.signing_secret,current)
        copied=self.client.post(self.path("reveal"),{},format="json",secure=True)
        self.assertEqual(copied.data["signing_secret"],current)
        actions=list(WorkspaceAuditEvent.objects.filter(account=self.workspace).values(
            "action","subject","metadata",
        ))
        self.assertCountEqual([row["action"] for row in actions],[
            "destination_signing_secret_revealed","destination_signing_secret_rotated",
            "destination_signing_secret_revealed",
        ])
        for row in actions:
            self.assertEqual(row["subject"],str(self.endpoint.pk))
            self.assertEqual(row["metadata"],{"project_id":str(self.project.pk)})
        self.assertNotIn(original,str(actions))
        self.assertNotIn(current,str(actions))

    def test_dashboard_cannot_bypass_legacy_rotation_but_named_control_token_can(self):
        original = self.endpoint.signing_secret
        for version in ("v1", "v2"):
            legacy = (
                f"/control/{version}/projects/{self.project.pk}/"
                f"destinations/{self.endpoint.pk}/rotate-secret/"
            )
            response = self.client.post(legacy, {}, format="json", secure=True)
            self.assertEqual(response.status_code, 403, response.data)
            self.endpoint.refresh_from_db()
            self.assertEqual(self.endpoint.signing_secret, original)
        with override_settings(GO_DASHBOARD_PROJECT_ID=""):
            rotated = self.rotate()
        self.assertEqual(rotated.status_code, 200)
        self.assertEqual(rotated.data["projection_state"], "not_required")
        self.endpoint.refresh_from_db()
        current = self.endpoint.signing_secret
        self.authenticate(name="Named management token", deferred=False, login_method=None)
        legacy = (
            f"/control/v2/projects/{self.project.pk}/"
            f"destinations/{self.endpoint.pk}/rotate-secret/"
        )
        response = self.client.post(legacy, {}, format="json", secure=True)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotEqual(response.data["signing_secret"], current)
        self.assertEqual(
            self.client.post(self.path("reveal"), {}, format="json", secure=True).status_code, 403,
        )

    def test_scope_role_and_session_fail_closed(self):
        for endpoint in (self.sibling_endpoint,self.foreign_endpoint):
            response = self.client.post(
                self.path("reveal", endpoint=endpoint), {}, format="json", secure=True,
            )
            self.assertEqual(response.status_code,404,response.data)
            self.assertNotIn("signing_secret",response.data)
        self.authenticate(name="Management token",deferred=False)
        self.assertEqual(
            self.client.post(self.path("reveal"), {}, format="json", secure=True).status_code, 403,
        )
        self.token = self.authenticate()
        Project.objects.filter(pk=self.project.pk).update(is_active=False)
        denied = self.client.post(self.path("reveal"), {}, format="json", secure=True)
        self.assertEqual(denied.status_code, 404)
        Project.objects.filter(pk=self.project.pk).update(is_active=True)
        ControlToken.objects.filter(pk=self.token.pk).update(revoked_at=timezone.now())
        denied = self.client.post(self.path("reveal"), {}, format="json", secure=True)
        self.assertIn(denied.status_code, (401, 403))
        self.authenticate()
        AccountMembership.objects.filter(pk=self.member.pk).update(
            role=AccountMembership.Role.VIEWER,
        )
        self.assertEqual(
            self.client.post(self.path("reveal"), {}, format="json", secure=True).status_code, 403,
        )
        self.assertEqual(self.rotate().status_code,403)
        self.assertFalse(WorkspaceAuditEvent.objects.filter(
            account=self.workspace,action__startswith="destination_signing_secret_",
        ).exists())

    def test_signed_in_session_can_copy_reveal_and_rotate_without_another_code(self):
        for enrolled in (False, True):
            with self.subTest(enrolled=enrolled):
                login = timezone.now() - timedelta(minutes=30)
                if enrolled:
                    UserMFA.objects.filter(pk=self.mfa.pk).update(
                        encrypted_secret=_encrypt("JBSWY3DPEHPK3PXP"),
                        confirmed_at=login-timedelta(hours=1), enrollment_deferred=False,
                    )
                    self.token = self.authenticate(deferred=False, verified=True)
                ControlToken.objects.filter(pk=self.token.pk).update(
                    created_at=login, mfa_verified_at=login if enrolled else None,
                )
                with patch("apps.destinations.api_views._mail") as mail:
                    original = self.endpoint.signing_secret
                    for _ in range(2):
                        response = self.client.post(
                            self.path("reveal"), {}, format="json", secure=True,
                        )
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.data["signing_secret"], original)
                        self.assertIn("no-store", response["Cache-Control"])
                    self.assertEqual(self.rotate().status_code, 200)
                    self.endpoint.refresh_from_db()
                    self.assertNotEqual(self.endpoint.signing_secret, original)
                    self.assertFalse(DestinationSecretChallenge.objects.exists())
                    mail.assert_not_called()

    def start_stepup(self, operation="reveal"):
        return self.client.post(
            self.path("reveal").replace("dashboard-reveal-secret", "dashboard-secret-challenge"),
            {"operation": operation, "expected_updated_at": self.endpoint.updated_at.isoformat(),
             **({"confirm": True} if operation == "rotate" else {})},
            format="json", secure=True,
        )

    def test_deferred_email_stepup_single_use_scope_and_attempts(self):
        ControlToken.objects.filter(pk=self.token.pk).update(
            created_at=timezone.now()-timedelta(minutes=16),
        )
        with patch("apps.destinations.api_views._mail") as mail:
            started = self.start_stepup()
            self.assertEqual(started.status_code, 201, started.data)
            code = re.search(r"code is (\d{8})", mail.call_args.args[2]).group(1)
            mail.assert_called_once()
            self.assertEqual(self.start_stepup().status_code, 429)
        body = {"challenge": started.data["challenge"], "code": code}
        wrong = {**body, "code": "00000000" if code != "00000000" else "11111111"}
        self.assertEqual(
            self.client.post(self.path("reveal"), wrong, format="json", secure=True).status_code,
            403,
        )
        self.assertEqual(DestinationSecretChallenge.objects.get(pk=body["challenge"]).attempts, 1)
        self.assertEqual(self.client.post(
            self.path("reveal", endpoint=self.sibling_endpoint), body, format="json", secure=True,
        ).status_code, 404)
        response = self.client.post(self.path("reveal"), body, format="json", secure=True)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["signing_secret"], self.endpoint.signing_secret)
        self.assertEqual(
            DestinationSecretChallenge.objects.get(pk=body["challenge"]).code_digest, "",
        )
        self.assertEqual(
            self.client.post(self.path("reveal"), body, format="json", secure=True).status_code,
            403,
        )
        self.token.refresh_from_db()
        self.assertLess(self.token.created_at, timezone.now()-timedelta(minutes=15))

    def test_stepup_expiry_action_revision_and_current_membership_refuse(self):
        ControlToken.objects.filter(pk=self.token.pk).update(
            created_at=timezone.now()-timedelta(minutes=16),
        )
        with patch("apps.destinations.api_views._mail") as mail:
            started = self.start_stepup()
            self.assertEqual(started.status_code, 201, started.data)
            code = re.search(r"code is (\d{8})", mail.call_args.args[2]).group(1)
        body = {"challenge": started.data["challenge"], "code": code}
        original = self.endpoint.signing_secret
        wrong_operation = self.client.post(self.path("rotate"), {
            **body, "confirm": True, "expected_updated_at": self.endpoint.updated_at.isoformat(),
        }, format="json", secure=True)
        self.assertEqual(wrong_operation.status_code, 403)
        row = DestinationSecretChallenge.objects.get(pk=body["challenge"])
        self.assertIsNone(row.used_at)
        self.assertEqual(row.attempts, 0)
        row.expires_at = timezone.now()-timedelta(seconds=1)
        row.save(update_fields=["expires_at"])
        self.assertEqual(
            self.client.post(self.path("reveal"), body, format="json", secure=True).status_code,
            403,
        )
        row.expires_at = timezone.now()+timedelta(minutes=1)
        row.save(update_fields=["expires_at"])
        self.endpoint.name = "Changed destination"
        self.endpoint.save(update_fields=["name","updated_at"])
        self.assertEqual(
            self.client.post(self.path("reveal"), body, format="json", secure=True).status_code,
            403,
        )
        row.endpoint_revision = self.endpoint.updated_at
        row.save(update_fields=["endpoint_revision"])
        AccountMembership.objects.filter(pk=self.member.pk).update(
            role=AccountMembership.Role.VIEWER,
        )
        self.assertEqual(
            self.client.post(self.path("reveal"), body, format="json", secure=True).status_code,
            403,
        )
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.signing_secret, original)
        self.assertFalse(WorkspaceAuditEvent.objects.filter(
            account=self.workspace, action__startswith="destination_signing_secret_",
        ).exists())

    def test_enrolled_totp_stepup_rotation_exact_revision(self):
        seed = "JBSWY3DPEHPK3PXP"
        UserMFA.objects.filter(pk=self.mfa.pk).update(
            encrypted_secret=_encrypt(seed), confirmed_at=timezone.now()-timedelta(hours=1),
            enrollment_deferred=False,
        )
        self.token = self.authenticate(deferred=False, verified=True)
        ControlToken.objects.filter(pk=self.token.pk).update(
            created_at=timezone.now()-timedelta(minutes=16),
            mfa_verified_at=timezone.now()-timedelta(minutes=16),
        )
        original = self.endpoint.signing_secret
        with patch("apps.destinations.api_views._mail") as mail:
            started = self.start_stepup("rotate")
            self.assertEqual(started.status_code, 201, started.data)
            self.assertEqual(started.data["method"], "totp")
            mail.assert_not_called()
        body = {"confirm": True, "expected_updated_at": self.endpoint.updated_at.isoformat(),
                "challenge": started.data["challenge"], "code": _totp(seed, int(time.time())//30)}
        response = self.client.post(self.path("rotate"), body, format="json", secure=True)
        self.assertEqual(response.status_code, 200, response.data)
        self.endpoint.refresh_from_db()
        self.assertNotEqual(self.endpoint.signing_secret, original)
        self.assertEqual(
            self.client.post(self.path("rotate"), body, format="json", secure=True).status_code,
            409,
        )

    def test_uncommissioned_saml_and_historical_browser_sessions_fail_closed(self):
        # The source schema exists, but this runtime does not commission SAML.
        # An exact token hash with that label must never become broad access.
        now = timezone.now()
        prefix = uuid4().hex[:16]
        raw = f"whrctl_{prefix}_synthetic-dashboard-session"
        token = ControlToken.objects.create(
            user=self.user, name="Dashboard session", login_method=ControlToken.LoginMethod.SAML,
            prefix=prefix, token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            last_four=raw[-4:], dashboard_without_mfa=True,
            expires_at=now+timedelta(minutes=30),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        response = self.client.post(self.path("reveal"), {}, format="json", secure=True)
        self.assertIn(response.status_code, (401,403))
        self.assertNotIn("signing_secret", response.data)
        ControlToken.objects.filter(pk=token.pk).update(login_method=None)
        response = self.client.post(self.path("reveal"), {}, format="json", secure=True)
        self.assertIn(response.status_code, (401,403))
        self.assertNotIn("signing_secret", response.data)
        self.assertFalse(DestinationSecretChallenge.objects.exists())
        self.assertFalse(WorkspaceAuditEvent.objects.filter(
            account=self.workspace, action__startswith="destination_signing_secret_",
        ).exists())
        self.authenticate()
        legacy = self.path("reveal").replace("/control/v2/", "/control/v1/")
        self.assertEqual(self.client.post(legacy, {}, format="json", secure=True).status_code, 404)


@override_settings(DASHBOARD_OPTIONAL_MFA=True)
class DashboardDestinationSecretConcurrencyTests(
    DashboardDestinationSecretsFixture, TransactionTestCase,
):
    @skipUnlessDBFeature("has_select_for_update_nowait")
    def test_concurrent_destination_lock_refuses_without_rotation_or_audit(self):
        original = self.endpoint.signing_secret
        revision = self.endpoint.updated_at
        locked = Event()
        release = Event()

        def hold_destination():
            try:
                with transaction.atomic():
                    Endpoint.objects.select_for_update().get(pk=self.endpoint.pk)
                    locked.set()
                    if not release.wait(10):
                        raise RuntimeError("Fixture lock release unavailable")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as executor:
            holder = executor.submit(hold_destination)
            try:
                self.assertTrue(locked.wait(5))
                refused = self.rotate(revision)
                self.assertEqual(refused.status_code, 403, refused.data)
                self.assertFalse(WorkspaceAuditEvent.objects.filter(
                    account=self.workspace, action__startswith="destination_signing_secret_",
                ).exists())
            finally:
                release.set()
            holder.result(timeout=10)
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.signing_secret, original)
        self.assertEqual(self.rotate(revision).status_code, 200)
        self.assertEqual(self.rotate(revision).status_code, 409)

    @skipUnlessDBFeature("has_select_for_update_nowait")
    def test_actor_role_revoked_after_initial_scope_is_rechecked(self):
        from apps.controlplane.access import get_project_membership

        original = self.endpoint.signing_secret

        def committed_demote():
            try:
                AccountMembership.objects.filter(pk=self.member.pk).update(
                    role=AccountMembership.Role.VIEWER,
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as executor:
            def read_then_revoke(user, project_id):
                result = get_project_membership(user, project_id)
                executor.submit(committed_demote).result(timeout=5)
                return result

            with patch("apps.destinations.api_views.get_project_membership",
                       side_effect=read_then_revoke):
                response = self.rotate()
        self.assertIn(response.status_code, (403,404))
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.signing_secret, original)
        self.assertFalse(WorkspaceAuditEvent.objects.filter(
            account=self.workspace, action__startswith="destination_signing_secret_",
        ).exists())

    @skipUnlessDBFeature("has_select_for_update_nowait")
    def test_concurrent_stepup_code_can_reveal_only_once(self):
        ControlToken.objects.filter(pk=self.token.pk).update(
            created_at=timezone.now()-timedelta(minutes=16),
        )
        with patch("apps.destinations.api_views._mail") as mail:
            started = self.client.post(
                self.path("reveal").replace(
                    "dashboard-reveal-secret", "dashboard-secret-challenge",
                ),
                {"operation": "reveal",
                 "expected_updated_at": self.endpoint.updated_at.isoformat()},
                format="json", secure=True,
            )
            self.assertEqual(started.status_code, 201, started.data)
            code = re.search(r"code is (\d{8})", mail.call_args.args[2]).group(1)
        auth = self.client._credentials["HTTP_AUTHORIZATION"]
        body = {"challenge": started.data["challenge"], "code": code}
        begin = Event()

        def consume():
            try:
                client = APIClient()
                client.credentials(HTTP_AUTHORIZATION=auth)
                begin.wait(5)
                return client.post(
                    self.path("reveal"), body, format="json", secure=True,
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            left = executor.submit(consume)
            right = executor.submit(consume)
            begin.set()
            self.assertCountEqual([left.result(timeout=10), right.result(timeout=10)], [200, 403])
        self.assertEqual(WorkspaceAuditEvent.objects.filter(
            account=self.workspace, action="destination_signing_secret_revealed",
        ).count(), 1)
