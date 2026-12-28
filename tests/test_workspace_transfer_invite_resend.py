"""Regression coverage for MFA-gated ownership transfers and invite renewal."""

import json
import time
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from apps.controlplane.models import (
    AccountMembership,
    ControlToken,
    UserMFA,
    WorkspaceAuditEvent,
    WorkspaceInvitation,
)
from apps.security.mfa import _totp, start_enrollment
from apps.security.passwordless import send_invitation, verified_user
from tests.project_fixtures import grant_test_team


@override_settings(
    DEBUG=True,
    HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride.com",
)
class OwnershipAndInvitationsTests(TestCase):
    def setUp(self):
        # TestCase resets the database, but the shared cache is persistent.
        cache.clear()
        self.owner = verified_user(
            email="first-owner@example.com",
            workspace_name="Transfer Workspace",
        )
        self.account = AccountMembership.objects.get(user=self.owner).account
        self.new_owner = get_user_model().objects.create_user(
            username="second-owner@example.com",
            email="second-owner@example.com",
        )
        self.new_owner.set_unusable_password()
        self.new_owner.save(update_fields=["password"])
        self.member = AccountMembership.objects.create(
            account=self.account,
            user=self.new_owner,
            role=AccountMembership.Role.DEVELOPER,
        )
        self.secret = self.enable_mfa(self.owner)
        self.token = self.issue_token(self.owner)
        self.url = f"/control/v1/workspaces/{self.account.pk}"

    def enable_mfa(self, user):
        _, secret = start_enrollment(user)
        UserMFA.objects.filter(user=user).update(confirmed_at=timezone.now())
        return secret

    def issue_token(self, user):
        _, raw = ControlToken.issue(
            user=user,
            name="Test privileged session",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        return raw

    def post(self, path, data, token=None):
        return self.client.post(
            path,
            json.dumps(data),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer " + (token or self.token),
        )

    def transfer(self, *, code=None, member_id=None, email=None, token=None):
        return self.post(
            self.url + "/owner/transfer/",
            {
                "member_id": member_id or str(self.member.pk),
                "confirm_email": email or self.new_owner.email,
                "code": code or _totp(self.secret, int(time.time()) // 30),
            },
            token=token,
        )

    def test_owner_transfer_demotes_owner_promotes_member_and_revokes_tokens(self):
        self.enable_mfa(self.new_owner)
        other_token = self.issue_token(self.new_owner)
        response = self.transfer()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["transferred"])
        old = AccountMembership.objects.get(user=self.owner)
        self.member.refresh_from_db()
        self.assertEqual(old.role, AccountMembership.Role.ADMIN)
        self.assertEqual(self.member.role, AccountMembership.Role.OWNER)
        for raw in (self.token, other_token):
            token = ControlToken.objects.get(prefix=raw.split("_")[1])
            self.assertFalse(token.is_usable())
        self.assertTrue(
            WorkspaceAuditEvent.objects.filter(
                account=self.account,
                actor=self.owner,
                action="member.owner_transferred",
            ).exists()
        )

    def test_transfer_rejects_recipient_who_already_owns_workspace(self):
        self.enable_mfa(self.new_owner)
        other_owner = verified_user(
            email="existing-owner@example.com", workspace_name="Other Workspace"
        )
        other_membership = AccountMembership.objects.get(user=other_owner)
        other_membership.user = self.new_owner
        other_membership.save(update_fields=["user"])

        response = self.transfer()
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("already owns an active workspace", str(response.json()))
        self.member.refresh_from_db()
        self.assertEqual(self.member.role, AccountMembership.Role.DEVELOPER)
        self.assertEqual(
            AccountMembership.objects.get(user=self.owner).role,
            AccountMembership.Role.OWNER,
        )
        self.assertFalse(
            WorkspaceAuditEvent.objects.filter(
                account=self.account, action="member.owner_transferred"
            ).exists()
        )

    def test_transfer_allows_recipient_with_only_retired_owned_workspace(self):
        self.enable_mfa(self.new_owner)
        other_owner = verified_user(
            email="retired-owner@example.com", workspace_name="Retired Workspace"
        )
        other_membership = AccountMembership.objects.get(user=other_owner)
        other_membership.user = self.new_owner
        other_membership.save(update_fields=["user"])
        other_membership.account.is_active = False
        other_membership.account.save(update_fields=["is_active"])

        response = self.transfer()
        self.assertEqual(response.status_code, 200, response.content)
        self.member.refresh_from_db()
        self.assertEqual(self.member.role, AccountMembership.Role.OWNER)

    def test_transfer_requires_correct_email_fresh_factor_and_recipient_mfa(self):
        self.assertEqual(self.transfer().status_code, 400)
        self.enable_mfa(self.new_owner)
        self.assertEqual(
            self.transfer(email="not-the-target@example.com").status_code, 400
        )
        self.assertEqual(self.transfer(code="not-a-code").status_code, 400)
        self.member.refresh_from_db()
        self.assertEqual(self.member.role, AccountMembership.Role.DEVELOPER)

    def test_fresh_factor_attempts_are_rate_limited_even_after_rollback(self):
        self.enable_mfa(self.new_owner)
        for _ in range(5):
            self.assertEqual(self.transfer(code="invalid-code").status_code, 400)
        blocked = self.transfer(code="invalid-code")
        self.assertEqual(blocked.status_code, 429)
        # An actual valid factor must also be refused until the lock expires.
        self.assertEqual(self.transfer().status_code, 429)
        self.assertEqual(
            AccountMembership.objects.get(user=self.owner).role,
            AccountMembership.Role.OWNER,
        )

    def test_only_current_owner_can_transfer(self):
        self.enable_mfa(self.new_owner)
        other_token = self.issue_token(self.new_owner)
        response = self.transfer(token=other_token)
        self.assertEqual(response.status_code, 403)
        self.member.refresh_from_db()
        self.assertEqual(self.member.role, AccountMembership.Role.DEVELOPER)

    def test_transfer_does_not_accept_foreign_member(self):
        foreign_owner = verified_user(
            email="other-owner@example.com", workspace_name="Foreign"
        )
        foreign_member = AccountMembership.objects.get(user=foreign_owner)
        self.enable_mfa(self.new_owner)
        response = self.transfer(
            member_id=str(foreign_member.pk), email=foreign_owner.email
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            AccountMembership.objects.get(user=self.owner).role,
            AccountMembership.Role.OWNER,
        )

    @patch("apps.security.passwordless._mail")
    def test_resend_replaces_old_invite_and_records_audit(self, mail):
        grant_test_team(self.account)
        old = send_invitation(
            account=self.account,
            email="invitee@example.com",
            role=AccountMembership.Role.VIEWER,
            invited_by=self.owner,
            base_url="https://hookstride.com",
        )
        original_mail = mail.call_args.args[2]
        path = self.url + f"/invitations/{old.pk}/resend/"
        response = self.post(path, {})
        self.assertEqual(response.status_code, 201, response.content)
        old.refresh_from_db()
        self.assertIsNotNone(old.revoked_at)
        new = WorkspaceInvitation.objects.get(pk=response.json()["id"])
        self.assertNotEqual(new.token_digest, old.token_digest)
        self.assertIsNone(new.revoked_at)
        self.assertNotEqual(original_mail, mail.call_args.args[2])
        # Retry the new invitation ID, not only the now-revoked one.
        # A stable workspace+recipient cooldown must reject the new ID too.
        renewed_path = self.url + f"/invitations/{new.pk}/resend/"
        self.assertEqual(self.post(renewed_path, {}).status_code, 429)
        self.assertTrue(
            WorkspaceAuditEvent.objects.filter(
                account=self.account,
                actor=self.owner,
                action="member.invitation_resent",
            ).exists()
        )

    @patch("apps.security.passwordless._mail")
    def test_mail_failure_preserves_previous_invitation(self, mail):
        grant_test_team(self.account)
        old = send_invitation(
            account=self.account,
            email="unreachable@example.com",
            role=AccountMembership.Role.VIEWER,
            invited_by=self.owner,
            base_url="https://hookstride.com",
        )
        mail.side_effect = ValueError("test mail failure")
        with self.assertRaises(ValueError):
            self.post(self.url + f"/invitations/{old.pk}/resend/", {})
        old.refresh_from_db()
        self.assertIsNone(old.revoked_at)
        self.assertEqual(
            WorkspaceInvitation.objects.filter(
                account=self.account,
                email=old.email,
                accepted_at__isnull=True,
                revoked_at__isnull=True,
            ).count(),
            1,
        )

    @patch("apps.security.passwordless._mail")
    def test_admin_cannot_revoke_owner_admin_invitation(self, mail):
        grant_test_team(self.account)
        self.member.role = AccountMembership.Role.ADMIN
        self.member.save(update_fields=["role"])
        self.enable_mfa(self.new_owner)
        admin_token = self.issue_token(self.new_owner)
        invitation = send_invitation(
            account=self.account, email="pending-admin@example.com",
            role=AccountMembership.Role.ADMIN, invited_by=self.owner,
            base_url="https://hookstride.com",
        )
        path = self.url + f"/invitations/{invitation.pk}/revoke/"
        self.assertEqual(self.post(path, {}, token=admin_token).status_code, 403)
        invitation.refresh_from_db()
        self.assertIsNone(invitation.revoked_at)
        self.assertEqual(self.post(path, {}).status_code, 200)
        invitation.refresh_from_db()
        self.assertIsNotNone(invitation.revoked_at)

    def test_actor_demoted_after_initial_check_cannot_remove_member(self):
        from apps.billing.workspace_entitlements import lock_workspace
        self.member.role = AccountMembership.Role.ADMIN
        self.member.save(update_fields=["role"])
        self.enable_mfa(self.new_owner)
        admin_token = self.issue_token(self.new_owner)
        target = get_user_model().objects.create_user(
            username="target@example.com", email="target@example.com"
        )
        target_member = AccountMembership.objects.create(account=self.account, user=target,
            role=AccountMembership.Role.VIEWER)
        def demote_on_lock(account_id, **kwargs):
            lock_workspace(account_id, **kwargs)
            AccountMembership.objects.filter(pk=self.member.pk).update(role=AccountMembership.Role.VIEWER)
        with patch("apps.workspaces.api_views.lock_workspace", side_effect=demote_on_lock):
            response = self.post(
                self.url + f"/members/{target_member.pk}/", {"action": "remove"}, token=admin_token
            )
        self.assertEqual(response.status_code, 403)
        target_member.refresh_from_db()
        self.assertTrue(target_member.is_active)


# Transactional PostgreSQL fixture: an unrelated admin may hold its user lock
# while waiting on the workspace. Transfer must not lock that unrelated user.
@override_settings(DEBUG=True, HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride.com")
class WorkspaceTransferLockOrderTests(TransactionTestCase):
    def test_transfer_does_not_lock_unrelated_admin_user(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event, current_thread

        from django.db import close_old_connections, connection, connections
        from django.test import Client

        from apps.billing.workspace_entitlements import lock_workspace

        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL row locks required")
        cache.clear()
        owner = verified_user(email="locking-owner@example.com", workspace_name="Locks")
        account = AccountMembership.objects.get(user=owner).account
        accounts = get_user_model().objects
        recipient = accounts.create_user(username="locking-recipient@example.com",
                                         email="locking-recipient@example.com")
        admin = accounts.create_user(username="locking-admin@example.com",
                                     email="locking-admin@example.com")
        viewer = accounts.create_user(username="locking-viewer@example.com")
        recipient_member = AccountMembership.objects.create(
            account=account, user=recipient, role=AccountMembership.Role.VIEWER
        )
        AccountMembership.objects.create(
            account=account, user=admin, role=AccountMembership.Role.ADMIN
        )
        viewer_member = AccountMembership.objects.create(
            account=account, user=viewer, role=AccountMembership.Role.VIEWER
        )
        for user in (owner, recipient, admin):
            _, secret = start_enrollment(user)
            UserMFA.objects.filter(user=user).update(confirmed_at=timezone.now())
            if user == owner:
                owner_code = _totp(secret, int(time.time()) // 30)
        tokens = {}
        for user in (owner, admin):
            _, tokens[user.pk] = ControlToken.issue(
                user=user, name="Test privileged session",
                expires_at=timezone.now() + timedelta(hours=1), mfa_verified=True,
            )
        transfer_locked, admin_entered = Event(), Event()

        def coordinated_lock(account_id, **kwargs):
            if current_thread().name.startswith("transfer"):
                lock_workspace(account_id, **kwargs)
                transfer_locked.set()
                if not admin_entered.wait(5):
                    raise RuntimeError("Admin did not reach workspace lock")
            else:
                admin_entered.set()
                lock_workspace(account_id, **kwargs)

        def call(user_id, suffix, body):
            close_old_connections()
            try:
                return Client().post(
                    f"/control/v2/workspaces/{account.pk}/{suffix}", json.dumps(body),
                    content_type="application/json",
                    HTTP_AUTHORIZATION="Bearer " + tokens[user_id],
                ).status_code
            finally:
                connections.close_all()

        with (
            patch("apps.workspaces.api_views.lock_workspace", side_effect=coordinated_lock),
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="transfer") as transfer,
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="admin") as mutation,
        ):
            first = transfer.submit(call, owner.pk, "owner/transfer/", {
                "member_id": str(recipient_member.pk), "confirm_email": recipient.email,
                "code": owner_code,
            })
            self.assertTrue(transfer_locked.wait(5))
            second = mutation.submit(call, admin.pk, f"members/{viewer_member.pk}/",
                                     {"action": "role", "role": "developer"})
            self.assertEqual(first.result(timeout=8), 200)
            self.assertEqual(second.result(timeout=8), 200)
        viewer_member.refresh_from_db()
        self.assertEqual(viewer_member.role, AccountMembership.Role.DEVELOPER)
