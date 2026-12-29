"""Real workspace API transactions with an isolated mail-provider response."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import httpx
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.controlplane.models import (
    AccountMembership,
    ControlToken,
    ProjectSubscription,
    UserMFA,
    WorkspaceAuditEvent,
    WorkspaceInvitation,
)
from apps.security.mfa import start_enrollment
from apps.security.passwordless import verified_user
from tests.project_fixtures import grant_test_team


@override_settings(
    DEBUG=True,
    RESEND_API_KEY="fixture-only",
    AUTH_EMAIL_FROM="test@example.invalid",
    HOOKSTRIDE_FRONTEND_ORIGIN="https://dashboard.example.invalid",
)
class WorkspaceInvitationDeliveryTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = verified_user(email="owner@example.invalid", workspace_name="QA")
        self.account = AccountMembership.objects.get(user=self.owner).account
        self.url = f"/control/v2/workspaces/{self.account.pk}"
        self.token = self.issue(self.owner)
        grant_test_team(self.account)

    def issue(self, user):
        start_enrollment(user)
        UserMFA.objects.filter(user=user).update(confirmed_at=timezone.now())
        return ControlToken.issue(
            user=user,
            name="fixture",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )[1]

    def post(self, suffix, payload=None, token=None):
        return self.client.post(
            self.url + suffix,
            payload or {},
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer " + (token or self.token),
        )

    def accepted(self):
        return self.response(200, {"id": str(uuid4())})

    def response(self, status, body):
        return httpx.Response(
            status, json=body, request=httpx.Request("POST", "https://api.resend.com/emails")
        )

    @patch("apps.security.passwordless.httpx.post")
    def test_actual_provider_acceptance_and_resend(self, mail):
        mail.side_effect = [self.accepted(), self.accepted()]
        response = self.post("/team/", {"email": "member@example.invalid", "role": "viewer"})
        self.assertEqual(response.status_code, 201, response.content)
        payload = response.json()
        self.assertEqual(payload["workspace_id"], str(self.account.pk))
        self.assertEqual(payload["email_dispatch"], "provider_accepted")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        invite = WorkspaceInvitation.objects.get(pk=payload["id"])
        mail_payload = mail.call_args.kwargs["json"]
        self.assertEqual(mail_payload["to"], ["member@example.invalid"])
        self.assertIn(
            "https://dashboard.example.invalid/app/invitations/accept/?token=", mail_payload["text"]
        )
        self.assertNotIn("token", payload)
        response = self.post(f"/invitations/{invite.pk}/resend/")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["email_dispatch"], "provider_accepted")
        replacement = WorkspaceInvitation.objects.get(pk=response.json()["id"])
        invite.refresh_from_db()
        self.assertIsNotNone(invite.revoked_at)
        self.assertNotEqual(invite.token_digest, replacement.token_digest)
        self.assertEqual(self.post(f"/invitations/{replacement.pk}/resend/").status_code, 429)
        self.assertEqual(mail.call_count, 2)

    @patch("apps.security.passwordless.httpx.post")
    def test_failure_never_claims_success_or_replaces_valid_pending_invitation(self, mail):
        for status, body in [
            (200, {}),
            (200, {"id": "not-a-receipt"}),
            (200, []),
            (200, {"id": "00000000-0000-0000-0000-000000000000"}),
            (429, {"error": "private fixture rejection"}),
        ]:
            with self.subTest(status=status, body=body):
                mail.return_value = self.response(status, body)
                response = self.post(
                    "/team/", {"email": "member@example.invalid", "role": "viewer"}
                )
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn("could not be confirmed", str(response.json()))
                self.assertFalse(WorkspaceInvitation.objects.filter(account=self.account).exists())
        mail.return_value = self.accepted()
        old = self.post("/team/", {"email": "member@example.invalid", "role": "viewer"}).json()[
            "id"
        ]
        mail.return_value = self.response(200, {})
        response = self.post(f"/invitations/{old}/resend/")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            WorkspaceInvitation.objects.filter(
                account=self.account, revoked_at__isnull=True
            ).count(),
            1,
        )
        self.assertFalse(
            WorkspaceAuditEvent.objects.filter(
                account=self.account, action="member.invitation_resent"
            ).exists()
        )
        mail.return_value = self.accepted()
        self.assertEqual(self.post(f"/invitations/{old}/resend/").status_code, 201)

    @patch("apps.security.passwordless.httpx.post")
    def test_role_tenant_and_expiry_reject_before_provider(self, mail):
        mail.return_value = self.accepted()
        foreign = verified_user(email="foreign@example.invalid", workspace_name="Foreign")
        foreign_token = self.issue(foreign)
        user = get_user_model().objects.create_user(
            username="member@example.invalid", email="member@example.invalid"
        )
        membership = AccountMembership.objects.create(
            account=self.account, user=user, role="developer"
        )
        token = self.issue(user)
        self.assertIn(
            self.post(
                "/team/", {"email": "invitee@example.invalid", "role": "viewer"}, foreign_token
            ).status_code,
            (403, 404),
        )
        self.assertEqual(
            self.post(
                "/team/", {"email": "invitee@example.invalid", "role": "viewer"}, token
            ).status_code,
            403,
        )
        membership.role = "admin"
        membership.save(update_fields=["role"])
        self.assertEqual(
            self.post(
                "/team/", {"email": "invitee@example.invalid", "role": "admin"}, token
            ).status_code,
            403,
        )
        self.assertEqual(mail.call_count, 0)
        response = self.post(
            "/team/", {"email": "invitee@example.invalid", "role": "viewer"}, token
        )
        self.assertEqual(response.status_code, 201, response.content)
        id = response.json()["id"]
        WorkspaceInvitation.objects.filter(pk=id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(self.post(f"/invitations/{id}/resend/").status_code, 404)
        self.assertEqual(mail.call_count, 1)

    @patch("apps.security.passwordless.httpx.post")
    def test_missing_config_and_timeout_do_not_create_invitation(self, mail):
        with self.settings(RESEND_API_KEY=""):
            response = self.post("/team/", {"email": "member@example.invalid", "role": "viewer"})
        self.assertEqual(response.status_code, 400, response.content)
        mail.assert_not_called()
        mail.side_effect = httpx.ReadTimeout("private test failure")
        response = self.post("/team/", {"email": "member@example.invalid", "role": "viewer"})
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(WorkspaceInvitation.objects.filter(account=self.account).exists())

    @patch("apps.security.passwordless.httpx.post")
    def test_free_and_mfa_unverified_reject_before_provider(self, mail):
        _, unverified = ControlToken.issue(
            user=self.owner,
            name="fixture without MFA",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=False,
        )
        self.assertEqual(
            self.post(
                "/team/", {"email": "member@example.invalid", "role": "viewer"}, unverified
            ).status_code,
            401,
        )
        ProjectSubscription.objects.filter(project__account=self.account).delete()
        self.assertEqual(
            self.post("/team/", {"email": "member@example.invalid", "role": "viewer"}).status_code,
            403,
        )
        mail.assert_not_called()
