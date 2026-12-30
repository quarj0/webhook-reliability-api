"""Regression tests: login cannot register an account or enroll MFA."""

import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.controlplane.models import EmailChallenge
from apps.security.passwordless import verified_user
from tests.project_fixtures import grant_test_team


@override_settings(
    DEBUG=True,
    GOOGLE_OAUTH_CLIENT_ID="tests-google-client",
    GOOGLE_OAUTH_CLIENT_SECRET="tests-google-secret",
)
class AuthenticationIntentTests(TestCase):
    def setUp(self):
        cache.clear()

    @patch("apps.security.passwordless._mail")
    def test_unregistered_email_signin_does_not_send_code_or_create_mfa(self, mail):
        response = self.client.post(
            "/control/v1/auth/email/start/",
            {"email": "missing@example.com"},
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["expires_in"], 600)
        self.assertTrue(response.json()["challenge"])
        self.assertFalse(EmailChallenge.objects.exists())
        self.assertFalse(get_user_model().objects.exists())
        mail.assert_not_called()
        denied = self.client.post(
            "/control/v1/auth/email/verify/",
            {"challenge": response.json()["challenge"], "code": "ABCDEFGH"},
            content_type="application/json",
            secure=True,
            HTTP_X_HOOKSTRIDE_MFA_FLOW="next",
        )
        self.assertEqual(denied.status_code, 400)
        self.assertFalse(get_user_model().objects.exists())
        self.assertNotIn("requires_mfa", denied.json())

    @patch("apps.security.passwordless._mail")
    def test_legacy_login_for_unknown_email_never_delivers_or_creates(self, mail):
        response = self.client.post(
            "/app/login/",
            {"email": "missing@example.com"},
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/app/verify/?challenge=", response["Location"])
        verification = self.client.get(response["Location"], secure=True)
        self.assertContains(verification, 'aria-label="Digit 8 of 8"')
        self.assertContains(verification, 'inputmode="numeric"')
        self.assertNotContains(verification, "My code includes letters")
        self.assertFalse(EmailChallenge.objects.exists())
        self.assertFalse(get_user_model().objects.exists())
        mail.assert_not_called()

    @patch("apps.security.passwordless._mail")
    def test_registered_account_email_login_sends_code_and_enforces_mfa(self, mail):
        user = verified_user(email="existing@example.com", workspace_name="Company")
        response = self.client.post(
            "/control/v1/auth/email/start/",
            {"email": "existing@example.com"},
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(EmailChallenge.objects.count(), 1)
        mail.assert_called_once()
        body = mail.call_args.args[2]
        code = re.search(r"code is ([0-9]{8})\b", body).group(1)
        verified = self.client.post(
            "/control/v1/auth/email/verify/",
            {"challenge": response.json()["challenge"], "code": code},
            content_type="application/json",
            secure=True,
            HTTP_X_HOOKSTRIDE_MFA_FLOW="next",
        )
        self.assertEqual(verified.status_code, 202, verified.content)
        self.assertTrue(verified.json()["requires_mfa"])
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(user.username, "existing@example.com")

    @patch("apps.security.passwordless._mail")
    def test_explicit_signup_still_provisions_after_verification(self, mail):
        response = self.client.post(
            "/control/v1/auth/email/start/",
            {"email": "new@example.com", "workspace_name": "New workspace"},
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(get_user_model().objects.count(), 0)
        code = re.search(r"code is ([0-9]{8})\b", mail.call_args.args[2]).group(1)
        verified = self.client.post(
            "/control/v1/auth/email/verify/",
            {"challenge": response.json()["challenge"], "code": code},
            content_type="application/json",
            secure=True,
            HTTP_X_HOOKSTRIDE_MFA_FLOW="next",
        )
        self.assertEqual(verified.status_code, 202, verified.content)
        self.assertEqual(get_user_model().objects.count(), 1)

    @override_settings(HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride-dev.example.test")
    @patch("apps.security.passwordless._mail")
    def test_invited_new_member_verifies_and_joins_only_invited_workspace(self, mail):
        from apps.controlplane.models import AccountMembership, WorkspaceInvitation
        from apps.security.passwordless import send_invitation
        from apps.webhooks.models import Account

        owner = verified_user(email="owner@example.com", workspace_name="Company")
        grant_test_team(Account.objects.get(), Account.objects.get().projects.get())
        account = Account.objects.get()
        send_invitation(
            account=account,
            email="invitee@example.com",
            role="developer",
            invited_by=owner,
            base_url="https://example.com",
        )
        token = mail.call_args.args[2].split("token=", 1)[1].split()[0]
        html = mail.call_args.kwargs["html"]
        link = f"https://example.com/app/invitations/accept/?token={token}"
        self.assertEqual(html.count(f'href="{link}"'), 2)
        self.assertNotIn(f">{link}<", html)
        self.assertIn("Join Company", html)
        self.assertIn("<strong>Developer</strong>", html)
        self.assertIn("<strong>7 days</strong>", html)
        mail.reset_mock()
        entry = self.client.get(
            "/app/invitations/accept/", {"token": token}, secure=True
        )
        self.assertEqual(entry.status_code, 302)
        self.assertIn("/app/login/", entry["Location"])
        start = self.client.post(
            "/app/login/", {"email": "invitee@example.com"}, secure=True
        )
        self.assertEqual(start.status_code, 302)
        code = re.search(r"code is ([0-9]{8})\b", mail.call_args.args[2]).group(1)
        challenge = EmailChallenge.objects.get(email="invitee@example.com")
        self.assertFalse(
            get_user_model().objects.filter(email="invitee@example.com").exists()
        )
        verified = self.client.post(
            "/app/verify/",
            {"challenge": str(challenge.pk), "code": code},
            secure=True,
        )
        self.assertEqual(verified.status_code, 302)
        self.assertEqual(Account.objects.count(), 1)
        new_user = get_user_model().objects.get(email="invitee@example.com")
        self.assertTrue(
            AccountMembership.objects.filter(
                account=account, user=new_user, is_active=True, role="developer"
            ).exists()
        )
        invite = WorkspaceInvitation.objects.get(email="invitee@example.com")
        self.assertIsNotNone(invite.accepted_at)
        dashboard = self.client.get(verified["Location"], secure=True)
        self.assertContains(dashboard, "Invitation accepted.")
        self.assertContains(dashboard, 'href="https://hookstride-dev.example.test/login"')
        self.assertNotContains(dashboard, token)
        refreshed = self.client.get(verified["Location"], secure=True)
        self.assertNotContains(refreshed, "Invitation accepted.")

    @patch("apps.security.passwordless._mail")
    def test_invite_email_mismatch_does_not_send_or_provision(self, mail):
        from apps.security.passwordless import send_invitation
        from apps.webhooks.models import Account

        owner = verified_user(email="owner@example.com", workspace_name="Company")
        grant_test_team(Account.objects.get(), Account.objects.get().projects.get())
        account = Account.objects.get()
        send_invitation(
            account=account,
            email="invitee@example.com",
            role="developer",
            invited_by=owner,
            base_url="https://example.com",
        )
        token = mail.call_args.args[2].split("token=", 1)[1].split()[0]
        mail.reset_mock()
        self.client.get("/app/invitations/accept/", {"token": token}, secure=True)
        response = self.client.post(
            "/app/login/", {"email": "attacker@example.com"}, secure=True
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(EmailChallenge.objects.count(), 0)
        self.assertFalse(
            get_user_model().objects.filter(email="attacker@example.com").exists()
        )
        mail.assert_not_called()
        self.assertNotIn("workspace_invite_completed", self.client.session)

    @patch("apps.security.passwordless._mail")
    def test_expired_invite_cannot_set_handoff_or_create_membership(self, mail):
        from apps.controlplane.models import AccountMembership
        from apps.security.passwordless import send_invitation
        from apps.webhooks.models import Account

        owner = verified_user(email="owner@example.com", workspace_name="Company")
        grant_test_team(Account.objects.get(), Account.objects.get().projects.get())
        invitee = verified_user(email="invitee@example.com", create_workspace=False)
        invite = send_invitation(
            account=Account.objects.get(),
            email=invitee.email,
            role="developer",
            invited_by=owner,
            base_url="https://example.com",
        )
        token = mail.call_args.args[2].split("token=", 1)[1].split()[0]
        invite.expires_at = timezone.now()
        invite.save(update_fields=["expires_at"])

        self.client.force_login(invitee)
        denied = self.client.post("/app/invitations/accept/", {"token": token}, secure=True)
        self.assertContains(denied, "This invitation has expired.")
        self.assertNotIn("workspace_invite_completed", self.client.session)
        self.assertFalse(AccountMembership.objects.filter(user=invitee).exists())
        invite.refresh_from_db()
        self.assertIsNone(invite.accepted_at)

    @patch("apps.security.passwordless._mail")
    def test_revoked_invitation_does_not_deliver_code(self, mail):
        from apps.controlplane.models import WorkspaceInvitation
        from apps.security.passwordless import send_invitation
        from apps.webhooks.models import Account

        owner = verified_user(email="owner@example.com", workspace_name="Company")
        grant_test_team(Account.objects.get(), Account.objects.get().projects.get())
        account = Account.objects.get()
        send_invitation(
            account=account,
            email="invitee@example.com",
            role="developer",
            invited_by=owner,
            base_url="https://example.com",
        )
        token = mail.call_args.args[2].split("token=", 1)[1].split()[0]
        WorkspaceInvitation.objects.filter(email="invitee@example.com").update(
            revoked_at=timezone.now()
        )
        mail.reset_mock()
        self.client.get("/app/invitations/accept/", {"token": token}, secure=True)
        response = self.client.post(
            "/app/login/", {"email": "invitee@example.com"}, secure=True
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EmailChallenge.objects.exists())
        mail.assert_not_called()
        self.assertFalse(
            get_user_model().objects.filter(email="invitee@example.com").exists()
        )

    @patch("apps.security.passwordless._mail")
    def test_revoking_invite_after_code_blocks_new_user_creation(self, mail):
        from apps.controlplane.models import WorkspaceInvitation
        from apps.security.passwordless import send_invitation
        from apps.webhooks.models import Account

        owner = verified_user(email="owner@example.com", workspace_name="Company")
        grant_test_team(Account.objects.get(), Account.objects.get().projects.get())
        account = Account.objects.get()
        send_invitation(
            account=account,
            email="invitee@example.com",
            role="developer",
            invited_by=owner,
            base_url="https://example.com",
        )
        token = mail.call_args.args[2].split("token=", 1)[1].split()[0]
        mail.reset_mock()
        self.client.get("/app/invitations/accept/", {"token": token}, secure=True)
        self.client.post("/app/login/", {"email": "invitee@example.com"}, secure=True)
        code = re.search(r"code is ([0-9]{8})\b", mail.call_args.args[2]).group(1)
        challenge = EmailChallenge.objects.get(email="invitee@example.com")
        WorkspaceInvitation.objects.filter(email="invitee@example.com").update(
            revoked_at=timezone.now()
        )
        denied = self.client.post(
            "/app/verify/", {"challenge": str(challenge.pk), "code": code}, secure=True
        )
        self.assertEqual(denied.status_code, 200)
        self.assertContains(denied, "Invalid or expired code.")
        self.assertFalse(
            get_user_model().objects.filter(email="invitee@example.com").exists()
        )

    @patch("apps.security.passwordless._mail")
    def test_registered_and_unknown_email_share_cooldown_response(self, mail):
        verified_user(email="member@example.com", workspace_name="Team")
        known = {"email": "member@example.com"}
        unknown = {"email": "nobody@example.com"}
        url = "/control/v1/auth/email/start/"
        known_first = self.client.post(
            url, known, content_type="application/json", secure=True
        )
        known_second = self.client.post(
            url, known, content_type="application/json", secure=True
        )
        self.assertEqual(known_first.status_code, 200)
        self.assertEqual(known_second.status_code, 400)
        self.assertEqual(mail.call_count, 1)

        unknown_first = self.client.post(
            url, unknown, content_type="application/json", secure=True
        )
        unknown_second = self.client.post(
            url, unknown, content_type="application/json", secure=True
        )
        self.assertEqual(unknown_first.status_code, known_first.status_code)
        self.assertEqual(unknown_second.status_code, known_second.status_code)
        self.assertEqual(unknown_second.json(), known_second.json())
        self.assertEqual(mail.call_count, 1)
        self.assertFalse(
            EmailChallenge.objects.filter(email="nobody@example.com").exists()
        )

    @patch("apps.security.passwordless._mail")
    @patch("apps.security.auth_views.finish_google")
    def test_new_invitee_can_google_signin_into_invited_workspace(
        self,
        finish_google,
        mail,
    ):
        from apps.controlplane.models import AccountMembership, WorkspaceInvitation
        from apps.security.passwordless import send_invitation
        from apps.webhooks.models import Account

        owner = verified_user(email="owner@example.com", workspace_name="Team")
        grant_test_team(Account.objects.get(), Account.objects.get().projects.get())
        account = Account.objects.get()
        send_invitation(
            account=account,
            email="invitee@example.com",
            role="developer",
            invited_by=owner,
            base_url="https://example.com",
        )
        token = mail.call_args.args[2].split("token=", 1)[1].split()[0]
        entry = self.client.get(
            "/app/invitations/accept/", {"token": token}, secure=True
        )
        self.assertEqual(entry.status_code, 302)
        finish_google.return_value = {
            "email": "invitee@example.com",
            "sub": "google-invite-subject",
            "name": "Invited Developer",
        }
        response = self.client.get("/app/google/callback/", secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Account.objects.count(), 1)
        member = get_user_model().objects.get(email="invitee@example.com")
        self.assertTrue(
            AccountMembership.objects.filter(
                user=member, account=account, is_active=True, role="developer"
            ).exists()
        )
        invite = WorkspaceInvitation.objects.get(email=member.email)
        self.assertIsNotNone(invite.accepted_at)
        self.assertNotIn("workspace_invite_token", self.client.session)

    @patch("apps.security.passwordless._mail")
    @patch("apps.security.auth_views.finish_google")
    def test_mismatched_google_email_cannot_accept_invitation(
        self,
        finish_google,
        mail,
    ):
        from apps.security.passwordless import send_invitation
        from apps.webhooks.models import Account

        owner = verified_user(email="owner@example.com", workspace_name="Team")
        grant_test_team(Account.objects.get(), Account.objects.get().projects.get())
        send_invitation(
            account=Account.objects.get(),
            email="invitee@example.com",
            role="developer",
            invited_by=owner,
            base_url="https://example.com",
        )
        token = mail.call_args.args[2].split("token=", 1)[1].split()[0]
        self.client.get("/app/invitations/accept/", {"token": token}, secure=True)
        finish_google.return_value = {
            "email": "wrong@example.com",
            "sub": "attacker-google-subject",
        }
        response = self.client.get("/app/google/callback/", secure=True)
        self.assertContains(response, "associated with a Hookstride account")
        self.assertFalse(
            get_user_model().objects.filter(email="wrong@example.com").exists()
        )

    @patch("apps.security.passwordless._mail")
    @patch("apps.security.auth_views.finish_google")
    def test_revoked_google_invite_cannot_provision(
        self,
        finish_google,
        mail,
    ):
        from apps.controlplane.models import WorkspaceInvitation
        from apps.security.passwordless import send_invitation
        from apps.webhooks.models import Account

        owner = verified_user(email="owner@example.com", workspace_name="Team")
        grant_test_team(Account.objects.get(), Account.objects.get().projects.get())
        send_invitation(
            account=Account.objects.get(),
            email="invitee@example.com",
            role="developer",
            invited_by=owner,
            base_url="https://example.com",
        )
        token = mail.call_args.args[2].split("token=", 1)[1].split()[0]
        self.client.get("/app/invitations/accept/", {"token": token}, secure=True)
        WorkspaceInvitation.objects.filter(email="invitee@example.com").update(
            revoked_at=timezone.now()
        )
        finish_google.return_value = {
            "email": "invitee@example.com",
            "sub": "revoked-subject",
        }
        response = self.client.get("/app/google/callback/", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            get_user_model().objects.filter(email="invitee@example.com").exists()
        )

    @patch("apps.security.passwordless._mail")
    @patch("apps.security.auth_views.finish_google")
    def test_existing_mfa_member_defers_invitation_until_mfa(
        self,
        finish_google,
        mail,
    ):
        from apps.controlplane.models import AccountMembership, WorkspaceInvitation
        from apps.security.passwordless import send_invitation
        from apps.webhooks.models import Account

        owner = verified_user(email="owner@example.com", workspace_name="Team")
        grant_test_team(Account.objects.get(), Account.objects.get().projects.get())
        account = Account.objects.get()
        user = verified_user(
            email="member@example.com",
            google_subject="linked-google-sub",
            google_name="Existing member",
        )
        send_invitation(
            account=account,
            email=user.email,
            role="admin",
            invited_by=owner,
            base_url="https://example.com",
        )
        token = mail.call_args.args[2].split("token=", 1)[1].split()[0]
        self.client.get("/app/invitations/accept/", {"token": token}, secure=True)
        finish_google.return_value = {
            "email": user.email,
            "sub": "linked-google-sub",
        }
        with (
            patch("apps.security.auth_views.has_mfa", return_value=True),
            patch("apps.security.auth_views.start_session_mfa_challenge"),
        ):
            response = self.client.get("/app/google/callback/", secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/app/mfa/", response["Location"])
        self.assertFalse(
            AccountMembership.objects.filter(user=user, account=account).exists()
        )
        invite = WorkspaceInvitation.objects.get(email=user.email)
        self.assertIsNone(invite.accepted_at)
        self.assertEqual(self.client.session["workspace_invite_token"], token)

    @patch("apps.security.google_api.verify_id_token")
    def test_unregistered_google_signin_rejected_without_mfa_or_user(self, verify):
        verify.return_value = {
            "sub": "google-new",
            "email": "unknown@gmail.com",
            "name": "Nobody",
        }
        response = self.client.post(
            "/control/v1/auth/google/verify/",
            {"id_token": "x" * 150, "nonce": "a" * 44},
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("isn't associated", response.content.decode())
        self.assertFalse(get_user_model().objects.exists())
        self.assertNotIn("requires_mfa", response.json())

    @patch("apps.security.google_api.verify_id_token")
    def test_explicit_google_signup_can_provision_and_then_enroll_mfa(self, verify):
        verify.return_value = {
            "sub": "google-new",
            "email": "unknown@gmail.com",
            "name": "Member",
        }
        response = self.client.post(
            "/control/v1/auth/google/verify/",
            {"id_token": "x" * 150, "nonce": "a" * 44, "signup": True},
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 202, response.content)
        self.assertTrue(response.json()["requires_mfa"])
        self.assertEqual(get_user_model().objects.count(), 1)
